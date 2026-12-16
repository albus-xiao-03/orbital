"""The Codex-side API of the continuity-aware bridge: ``/v2/`` (plan R1a sections 7.2, 7.5).

``delegate`` submits a task to the selected session; ``task`` reads (and waits for) its record;
``selection`` reads the selection, its transitions and the sessions; ``propose``, ``request``,
``follow`` and ``withdraw`` make, read and withdraw a request for a new session or a switch.
``skill_installations`` and ``register_skill`` read and make the engagement's skill
registrations; ``events`` reads a page of a task's events and ``follow_events`` reads on from
its own cursor until an actionable event, the task's settlement or the end of its time (plan
R2 section 7.1); ``reply`` answers a worker's question, and ``receipt`` and ``wait_receipt``
read the reply's receipt (plan R2 sections 6.3, 7.1).
Every call is signed with the coordinator credential under R1's scheme, and only a reply whose
signature verifies is believed. The client asks once for the bridge's capabilities and checks
what each call needs (plan R2 section 7.1): R1a's for every call, and R2's for the calls that
use them (``delegate`` all four, ``reply`` and ``receipt`` ``replies.v1``, ``events``
``events.v1``, the skill registrations ``skills.v1``). A submission is checked before it is
sent; a read, once its answer is a 404, since an R1 server answers every ``/v2/`` path so. A
missing capability is ``capability_missing``, and nothing is submitted.

The methods never raise for task, request, reply or communication outcomes; they raise
``ValueError`` only for invalid arguments. A transient failure is retried with R1's backoff; a
submission is resent unchanged, which is safe: the host answers an identical resubmission with
the record it holds (``200``), and the same reply sent again with its receipt, whatever
happened to the first copy. ``events`` and ``receipt`` are each one exchange (``events`` two
after an expired cursor), so that their callers pace their reads: ``follow_events`` and
``wait_receipt`` retry a transient failure each second.

With a retry store (plan R2 section 6.7), a read that shows a task settled deletes the task's
retry record ("settled and read"); ``delegate``'s own wait reads through :meth:`task` too.

No brief, proposal or reply that contains the coordinator credential this client holds is
sent (:meth:`SessionClient.credential_refusal`, plan R2 section 6.7). A task or a request the
host refused for carrying a credential it holds reads, for 24 hours, as that refusal (its
receipt); a task read so marks its retry record refused, unless a refusal or a changed
selection is marked already.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from orbital_core.bridges.client.client_config import ClientConfig
from orbital_core.bridges.client.http_transport import HttpTransport
from orbital_core.bridges.client.retry_record import RetryStore, RetryStoreError
from orbital_core.bridges.client.utils.bridge_client import (
    RETRYABLE_CODES,
    backoff_seconds,
    utc_now_text,
)
from orbital_core.bridges.client.utils.session_client import (
    GET_RECORD_STATUSES,
    POST_RECORD_STATUSES,
    ReplyOutcome,
    RequestOutcome,
    TaskOutcome,
    credential_rejection,
    missing_capability,
    offered_capabilities,
    read_document,
    receipt_read,
    record_outcome,
    recovery_cursor,
    refusal_receipt,
    reply_outcome,
    request_outcome,
)
from orbital_core.bridges.models.capabilities import (
    EVENTS_V1,
    R2_CAPABILITIES,
    REPLIES_V1,
    SKILLS_V1,
)
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.error_detail import ErrorDetail
from orbital_core.bridges.models.event_page import (
    DEFAULT_PAGE_EVENTS,
    MAX_PAGE_EVENTS,
    MAX_WAIT_SECONDS,
    TASK_EVENTS,
    EventPage,
)
from orbital_core.bridges.models.receipt_level import ReceiptLevel
from orbital_core.bridges.models.reply_receipt import TASK_REPLIES, ReplyReceipt, ReplyRequest
from orbital_core.bridges.models.request_state import RequestState
from orbital_core.bridges.models.task_record import ReportsState
from orbital_core.bridges.models.utils import is_task_id
from orbital_core.bridges.reports.utils import CredentialGuard
from orbital_core.bridges.utils import (
    CAPABILITIES_PATH,
    SELECTION_PATH,
    SESSION_REQUESTS_PATH,
    SESSIONS_PATH,
    SKILL_INSTALLATIONS_PATH,
    TRANSITIONS_PATH,
    V2_TASKS_PATH,
    WITHDRAW,
    decode_json_object,
    encode_json,
    join_path,
)

MAX_TRANSITIONS_PAGE = 500

EVENTS_TIMEOUT_MARGIN_SECONDS = 5.0
"""How much sooner than the request timeout the host's wait for events ends: ``events`` asks
for at most the timeout less this, so the host answers before the exchange times out."""

FOLLOW_PAUSE_SECONDS = 1.0
"""``follow_events`` and ``wait_receipt`` read at most once a second while nothing arrives or
changes, or a read fails."""

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class EventFollow:
    """What :meth:`SessionClient.follow_events` read.

    * ``page``: the last page read, ``None`` when no read succeeded;
    * ``next_after``: the cursor to read on from;
    * ``actionable``, ``gaps``: the actionable event ids and the gaps of every page read (an
      expired cursor's range among them, :meth:`SessionClient.events`);
    * ``error``: the failure that ended it, a refusal or the transient failure of its last read
      when its time ran out; ``None`` when it ended on its condition, on its stream's end or
      on its time after a read;
    * ``host_instances``: the host service's instances its reads met, in order: more than one
      when the host restarted meanwhile, its events kept and the read gone on from its cursor
      (plan R2 section 6.6).
    """

    task_id: str
    page: EventPage | None
    next_after: int
    actionable: tuple[str, ...]
    gaps: tuple[tuple[int, int], ...]
    error: ErrorDetail | None
    host_instances: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ReceiptWait:
    """What :meth:`SessionClient.wait_receipt` read.

    * ``receipt``: the last receipt read, ``None`` when no read succeeded;
    * ``reached``: whether that receipt shows the level waited for;
    * ``error``: the failure that ended it, a refusal or the transient failure of its last read
      when its time ran out; ``None`` when it ended on the level, on a receipt that can no
      longer show it or on its time after a read.
    """

    task_id: str
    reply_id: str
    receipt: ReplyReceipt | None
    reached: bool
    error: ErrorDetail | None


class SessionClient:
    """Submits tasks to the selected session and reads the host's records of them."""

    def __init__(
        self,
        config: ClientConfig,
        *,
        transport: HttpTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        retries: RetryStore | None = None,
    ) -> None:
        self._config = config
        self._transport = transport if transport is not None else HttpTransport(config)
        self._clock = clock
        self._sleep = sleep
        self._retries = retries
        self._offered: tuple[str, ...] | None = None

    @property
    def config(self) -> ClientConfig:
        return self._config

    @property
    def retries(self) -> RetryStore | None:
        """The retry store ``delegate`` writes its records in (plan R2 section 6.7)."""
        return self._retries

    def capabilities(self, *needed: str) -> ErrorDetail | None:
        """``None`` once the bridge has shown it offers R1a's continuity-aware API and each of
        *needed* (R2's names a call uses); the list is asked once per client."""
        if self._offered is None:
            reply = self._exchange("GET", CAPABILITIES_PATH, deadline=None)
            if isinstance(reply, ErrorDetail):
                return reply
            offered = offered_capabilities(*reply, self._config.url)
            if isinstance(offered, ErrorDetail):
                return offered
            self._offered = offered
        return missing_capability(self._offered, needed, self._config.url)

    def credential_refusal(self, what: str, *texts: str) -> ErrorDetail | None:
        """``payload_contains_credential`` when one of *texts* (*what*'s: a brief, a
        proposal's brief and purpose, a reply) contains the coordinator credential this
        client holds, judged before anything is written or sent (plan R2 section 6.7);
        ``None`` otherwise. The host checks every credential it holds again, and keeps a
        receipt of a brief or proposal it refuses."""
        guard = CredentialGuard(texts=self._config.key_texts)
        if not any(guard.found_in(text) for text in texts):
            return None
        return ErrorDetail(
            ErrorCode.PAYLOAD_CONTAINS_CREDENTIAL,
            f"The {what} contains the coordinator credential this client holds; nothing was "
            "written or sent. Remove the credential and send it again.",
        )

    def delegate(self, submission: Mapping[str, Any]) -> TaskOutcome:
        """``POST /v2/tasks`` with *submission* (the request body, ``task_id`` included)."""
        task_id = submission.get("task_id")
        if not isinstance(task_id, str) or not is_task_id(task_id):
            raise ValueError("task_id must be a canonical, lowercase UUID version 4")
        refused = self.credential_refusal("brief", *_texts(submission, "prompt"))
        if refused is not None:
            return TaskOutcome(task_id, error=refused)
        problem = self.capabilities(*R2_CAPABILITIES)
        if problem is not None:
            return TaskOutcome(task_id, error=problem)
        body = encode_json(dict(submission))
        if len(body) > self._config.max_request_bytes:
            return TaskOutcome.failure(
                task_id,
                ErrorCode.PAYLOAD_TOO_LARGE,
                f"The request is {len(body)} bytes, over the {self._config.max_request_bytes}-"
                "byte limit; it was not sent.",
            )
        reply = self._exchange("POST", V2_TASKS_PATH, body, deadline=None)
        if isinstance(reply, ErrorDetail):
            return TaskOutcome.failure(
                task_id,
                reply.code,
                f"{reply.message} The submission was not confirmed: the task may or may not have "
                f"been accepted. Check with: orbital-bridge task {task_id}",
            )
        return record_outcome(task_id, *reply, POST_RECORD_STATUSES)

    def task(self, task_id: str, *, max_wait_seconds: float = 0.0) -> TaskOutcome:
        """``GET /v2/tasks/<id>``, waiting up to *max_wait_seconds* for it to settle (``0``
        reads once). Stopping waiting never cancels the task. A wait that ends while the task
        is deferred for capacity, before its dispatch, returns its record as last read, which
        shows the deferral (plan R2 section 6.6, D18), rather than ``wait_deadline_reached``.
        A record read settled deletes the task's retry record, but for one closed
        ``stale_selection``: the CLI marks that one, so that no resend sends the brief again
        (plan R2 sections 6.6, 6.7). A task the host refused for carrying a credential it
        holds reads, for 24 hours, as that refusal (its receipt), which marks the task's
        retry record refused, unless a refusal or a changed selection is marked already
        (plan R2 section 6.7)."""
        if not is_task_id(task_id):
            raise ValueError("task_id must be a canonical, lowercase UUID version 4")
        if (
            isinstance(max_wait_seconds, bool)
            or not isinstance(max_wait_seconds, int | float)
            or not math.isfinite(max_wait_seconds)
            or max_wait_seconds < 0
        ):
            raise ValueError("max_wait_seconds must be a non-negative number")
        budget = float(max_wait_seconds)
        deadline = self._clock() + budget
        last_running: str | None = None
        path = join_path(V2_TASKS_PATH, task_id)
        while True:
            reply = self._exchange("GET", path, deadline=deadline)
            if isinstance(reply, ErrorDetail):
                note = (
                    f" The task was last confirmed running at {last_running}"
                    if last_running
                    else " The task's state is not confirmed"
                )
                return TaskOutcome.failure(
                    task_id,
                    reply.code,
                    f"{reply.message}{note}; it may still be running. Read it again with: "
                    f"orbital-bridge task {task_id}",
                )
            if reply[0] == 404:
                problem = self.capabilities()
                if problem is not None:
                    return TaskOutcome(task_id, error=problem)
            refused = refusal_receipt(*reply, "task_id", task_id, f"task {task_id}")
            if refused is not None:
                if refused.code is ErrorCode.PAYLOAD_CONTAINS_CREDENTIAL:
                    self._learn_refusal(task_id, refused.code)
                return TaskOutcome(task_id, error=refused)
            outcome = record_outcome(task_id, *reply, GET_RECORD_STATUSES)
            if outcome.record is not None and outcome.settled and not outcome.stale_selection:
                self._forget(task_id)
            if outcome.settled or budget == 0:
                return outcome
            last_running = utc_now_text()
            remaining = deadline - self._clock()
            if remaining <= 0:
                if outcome.record is not None and outcome.record.deferred is not None:
                    return outcome
                return TaskOutcome.failure(
                    task_id,
                    ErrorCode.WAIT_DEADLINE_REACHED,
                    f"Stopped waiting after {budget:g} s; the task was still running at "
                    f"{last_running}. Read it again with: orbital-bridge task {task_id}",
                )
            self._sleep(min(self._config.poll_interval_seconds, remaining))

    def events(
        self,
        task_id: str,
        *,
        after: int = 0,
        limit: int = DEFAULT_PAGE_EVENTS,
        wait: float = 0.0,
    ) -> EventPage | ErrorDetail:
        """``GET /v2/tasks/<id>/events`` (plan R2 section 7.1): the task's events after sequence
        *after*, at most *limit*, the host waiting up to *wait* seconds until one of them is
        actionable, the page is full or the settled task has nothing more to report.

        The wait goes in whole seconds, at most 25 (D7) and at most the request timeout less
        :data:`EVENTS_TIMEOUT_MARGIN_SECONDS`. One exchange (two after an expired cursor,
        below): a transient failure is returned, not retried, since the caller paces its reads.

        A cursor whose events the host no longer holds (``410 cursor_expired``: the task's
        record was reduced to its tombstone, and its events with it) is read again once, at
        once, from the recovery cursor the answer names (``earliest_retained_seq`` - 1), and
        the expired range, ``[after + 1, earliest_retained_seq - 1]``, comes first among that
        page's ``gaps`` (plan R2 section 6.6: the client reads from there and reports the
        gap). A second ``cursor_expired`` is returned as the error."""
        if not is_task_id(task_id):
            raise ValueError("task_id must be a canonical, lowercase UUID version 4")
        _check_cursor(after)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 0 < limit <= MAX_PAGE_EVENTS
        ):
            raise ValueError(f"limit must be an integer from 1 to {MAX_PAGE_EVENTS}")
        whole = self._whole_wait(wait)
        reply = self._read_events(task_id, after, limit, whole)
        if isinstance(reply, ErrorDetail):
            return reply
        recovery = recovery_cursor(*reply, task_id)
        if recovery is None:
            return self._event_page(task_id, after, *reply)
        if recovery <= after:
            return ErrorDetail(
                ErrorCode.INVALID_RESPONSE,
                f"The bridge's cursor_expired names the recovery cursor {recovery}, not past "
                f"the read of task {task_id} after {after}.",
            )
        reply = self._read_events(task_id, recovery, limit, whole)
        if isinstance(reply, ErrorDetail):
            return reply
        page = self._event_page(task_id, recovery, *reply)
        if isinstance(page, ErrorDetail):
            return page
        return replace(page, gaps=_merged([(after + 1, recovery), *page.gaps]))

    def _read_events(
        self, task_id: str, after: int, limit: int, whole: int
    ) -> tuple[int, bytes] | ErrorDetail:
        """One exchange of :meth:`events`: the read of *task_id*'s events after *after*."""
        path = join_path(V2_TASKS_PATH, task_id, TASK_EVENTS)
        query = f"?after={after}&limit={limit}&wait={whole}"
        # A deadline already reached: _exchange returns a transient failure as it is.
        return self._exchange("GET", path + query, deadline=self._clock())

    def _event_page(
        self, task_id: str, after: int, status: int, body: bytes
    ) -> EventPage | ErrorDetail:
        """The page of a **verified** answer to the read of *task_id*'s events after *after*,
        checked against that read, or the answer's error."""
        if status == 404:
            problem = self.capabilities(EVENTS_V1)
            if problem is not None:
                return problem
        document = read_document(status, body)
        if isinstance(document, ErrorDetail):
            return document
        try:
            page = EventPage.from_dict(document)
        except ValueError as exc:
            return ErrorDetail(ErrorCode.INVALID_RESPONSE, f"Invalid event page ({exc}).")
        if (
            page.task_id != task_id
            or page.next_after < after
            or (page.events and page.events[0].seq <= after)
        ):
            return ErrorDetail(
                ErrorCode.INVALID_RESPONSE,
                f"The event page does not answer the read of task {task_id} after {after}.",
            )
        return page

    def follow_events(
        self,
        task_id: str,
        report: Callable[[EventPage], None],
        *,
        after: int = 0,
        until_settled: bool = False,
        max_wait_seconds: float = MAX_WAIT_SECONDS,
    ) -> EventFollow:
        """Read *task_id*'s events from *after* on, calling *report* with every page that has
        events, until an actionable event is read (with *until_settled*: until the task is read
        settled), until its stream ends (the task settled, its reports final and every event
        read) or until *max_wait_seconds* have passed (plan R2 section 7.1, D7).

        Each read waits for what is left of the time, at most 25 s. A read that brings nothing,
        or fails, is not repeated within :data:`FOLLOW_PAUSE_SECONDS`. A transient failure (one
        R1 retries) is retried within the time; any other ends it at once. Stopping never
        changes the task.

        A page from another host service instance than the last (``host_instance_id``) means
        the host restarted: its events are kept, so the read goes on from its cursor, and the
        result names each instance met (plan R2 section 6.6)."""
        if not is_task_id(task_id):
            raise ValueError("task_id must be a canonical, lowercase UUID version 4")
        _check_cursor(after)
        deadline = self._clock() + _seconds(max_wait_seconds, "max_wait_seconds")
        cursor = after
        last: EventPage | None = None
        actionable: list[str] = []
        gaps: list[tuple[int, int]] = []
        instances: list[str] = []
        error: ErrorDetail | None = None
        while True:
            began = self._clock()
            found = self.events(
                task_id, after=cursor, wait=min(max(deadline - began, 0.0), MAX_WAIT_SECONDS)
            )
            brought = False
            if isinstance(found, ErrorDetail):
                error = found
                if found.code not in RETRYABLE_CODES:
                    break
            else:
                error = None
                last = found
                cursor = found.next_after
                if not instances or instances[-1] != found.host_instance_id:
                    instances.append(found.host_instance_id)
                actionable.extend(found.actionable)
                gaps.extend(found.gaps)
                brought = bool(found.events)
                if brought:
                    report(found)
                if _follow_ends(found, until_settled=until_settled):
                    break
            now = self._clock()
            pause = 0.0 if brought else max(0.0, began + FOLLOW_PAUSE_SECONDS - now)
            if now + pause >= deadline:
                break
            if pause > 0:
                self._sleep(pause)
        return EventFollow(
            task_id=task_id,
            page=last,
            next_after=cursor,
            actionable=tuple(actionable),
            gaps=_merged(gaps),
            error=error,
            host_instances=tuple(instances),
        )

    def reply(self, task_id: str, request: ReplyRequest) -> ReplyOutcome:
        """``POST /v2/tasks/<id>/replies`` with *request* (plan R2 sections 6.3, 7.1): the reply
        to one of the task's questions, its id chosen before any I/O. A transient failure is
        retried, which is safe: the host looks a reply up by its id first and answers the same
        reply sent again with its receipt (``200``), whatever happened to the first copy."""
        if not is_task_id(task_id):
            raise ValueError("task_id must be a canonical, lowercase UUID version 4")
        reply_id = request.reply_id
        refused = self.credential_refusal("reply", request.body)
        if refused is not None:
            return ReplyOutcome(reply_id, error=refused)
        problem = self.capabilities(REPLIES_V1)
        if problem is not None:
            return ReplyOutcome(reply_id, error=problem)
        body = encode_json(request.to_dict())
        if len(body) > self._config.max_request_bytes:
            return ReplyOutcome.failure(
                reply_id,
                ErrorCode.PAYLOAD_TOO_LARGE,
                f"The request is {len(body)} bytes, over the {self._config.max_request_bytes}-"
                "byte limit; it was not sent.",
            )
        path = join_path(V2_TASKS_PATH, task_id, TASK_REPLIES)
        reply = self._exchange("POST", path, body, deadline=None)
        if isinstance(reply, ErrorDetail):
            return ReplyOutcome.failure(
                reply_id,
                reply.code,
                f"{reply.message} The reply was not confirmed: the host may or may not hold it. "
                f"Sending it again with --reply-id {reply_id} and the same body is safe: a "
                "reply the host holds is answered with its receipt.",
            )
        return reply_outcome(reply_id, task_id, *reply)

    def receipt(
        self, task_id: str, reply_id: str, *, wait: float = 0.0
    ) -> ReplyReceipt | ErrorDetail:
        """``GET /v2/tasks/<id>/replies/<reply_id>`` (plan R2 section 7.1): the reply's
        receipt, the host waiting up to *wait* seconds for it to change.

        The wait goes in whole seconds, at most 25 (D7) and at most the request timeout less
        :data:`EVENTS_TIMEOUT_MARGIN_SECONDS`, as :meth:`events`'s does. One exchange: a
        transient failure is returned, not retried, since the caller paces its reads."""
        if not is_task_id(task_id) or not is_task_id(reply_id):
            raise ValueError("task_id and reply_id must be canonical, lowercase UUIDs version 4")
        whole = self._whole_wait(wait)
        path = join_path(V2_TASKS_PATH, task_id, TASK_REPLIES, reply_id)
        # A deadline already reached: _exchange returns a transient failure as it is.
        reply = self._exchange("GET", f"{path}?wait={whole}", deadline=self._clock())
        if isinstance(reply, ErrorDetail):
            return reply
        status, body = reply
        if status == 404:
            problem = self.capabilities(REPLIES_V1)
            if problem is not None:
                return problem
        return receipt_read(task_id, reply_id, status, body)

    def wait_receipt(
        self,
        task_id: str,
        reply_id: str,
        level: ReceiptLevel,
        *,
        max_wait_seconds: float = MAX_WAIT_SECONDS,
    ) -> ReceiptWait:
        """Read the reply's receipt until it shows *level* itself (never "a level at least
        *level*"), until it can no longer show it (``not_delivered`` excludes every level
        beyond ``accepted``) or until *max_wait_seconds* have passed (plan R2 sections 6.3,
        7.4).

        Each read waits on the host for what is left of the time, at most 25 s, and returns
        once the receipt changes. A read that brings no change, or fails, is not repeated
        within :data:`FOLLOW_PAUSE_SECONDS`. A transient failure is retried within the time;
        any other ends it at once. Waiting never changes the reply."""
        if not isinstance(level, ReceiptLevel):
            raise ValueError("level must be a receipt level")
        deadline = self._clock() + _seconds(max_wait_seconds, "max_wait_seconds")
        last: ReplyReceipt | None = None
        error: ErrorDetail | None = None
        while True:
            began = self._clock()
            found = self.receipt(
                task_id, reply_id, wait=min(max(deadline - began, 0.0), MAX_WAIT_SECONDS)
            )
            changed = False
            if isinstance(found, ErrorDetail):
                error = found
                if found.code not in RETRYABLE_CODES:
                    break
            else:
                error = None
                changed = found != last
                last = found
                if found.has(level) or not found.admits(level):
                    break
            now = self._clock()
            pause = 0.0 if changed else max(0.0, began + FOLLOW_PAUSE_SECONDS - now)
            if now + pause >= deadline:
                break
            if pause > 0:
                self._sleep(pause)
        return ReceiptWait(
            task_id=task_id,
            reply_id=reply_id,
            receipt=last,
            reached=last is not None and last.has(level),
            error=error,
        )

    def selection(self) -> dict[str, Any] | ErrorDetail:
        """``GET /v2/selection``: the engagement, the selection, the working state."""
        return self._read(SELECTION_PATH)

    def transitions(self, *, after: int = 0, limit: int = 100) -> dict[str, Any] | ErrorDetail:
        """``GET /v2/transitions``: the transitions after sequence *after*."""
        if not 0 < limit <= MAX_TRANSITIONS_PAGE or after < 0:
            raise ValueError(f"limit is 1 to {MAX_TRANSITIONS_PAGE}, after at least 0")
        return self._read(f"{TRANSITIONS_PATH}?after={after}&limit={limit}")

    def sessions(self) -> dict[str, Any] | ErrorDetail:
        """``GET /v2/sessions``: the engagement's sessions."""
        return self._read(SESSIONS_PATH)

    def skill_installations(self) -> dict[str, Any] | ErrorDetail:
        """``GET /v2/skills/installations`` (plan R2 section 7.1): the open engagement's skill
        registrations, its worker skill's included, and the launcher's scope."""
        reply = self._exchange("GET", SKILL_INSTALLATIONS_PATH, deadline=None)
        if isinstance(reply, ErrorDetail):
            return reply
        status, body = reply
        if status == 404:
            problem = self.capabilities(SKILLS_V1)
            if problem is not None:
                return problem
        return read_document(status, body)

    def register_skill(
        self, submission: Mapping[str, Any]
    ) -> tuple[dict[str, Any], bool] | ErrorDetail:
        """``POST /v2/skills/installations`` with *submission* (plan R2 section 7.1): the
        answer and whether the registration is new (``201``) or an identical one (``200``).
        A transient failure is retried: the same installation registered again changes
        nothing."""
        problem = self.capabilities(SKILLS_V1)
        if problem is not None:
            return problem
        body = encode_json(dict(submission))
        if len(body) > self._config.max_request_bytes:
            return ErrorDetail(
                ErrorCode.PAYLOAD_TOO_LARGE,
                f"The registration is {len(body)} bytes, over the "
                f"{self._config.max_request_bytes}-byte limit; it was not sent.",
            )
        reply = self._exchange("POST", SKILL_INSTALLATIONS_PATH, body, deadline=None)
        if isinstance(reply, ErrorDetail):
            return reply
        status, raw = reply
        if status in (200, 201):
            try:
                return decode_json_object(raw), status == 201
            except ValueError as exc:
                return ErrorDetail(ErrorCode.INVALID_RESPONSE, f"Invalid reply ({exc}).")
        found = read_document(status, raw)
        if isinstance(found, ErrorDetail):
            return found
        return ErrorDetail(ErrorCode.INVALID_RESPONSE, f"Unexpected status {status}.")

    def propose(self, submission: Mapping[str, Any]) -> RequestOutcome:
        """``POST /v2/session-requests`` with *submission* (the request body, ``request_id``
        included)."""
        request_id = _request_id(submission.get("request_id"))
        refused = self.credential_refusal("proposal", *_texts(submission, "brief", "purpose"))
        if refused is not None:
            return RequestOutcome(request_id, error=refused)
        problem = self.capabilities()
        if problem is not None:
            return RequestOutcome(request_id, error=problem)
        body = encode_json(dict(submission))
        if len(body) > self._config.max_request_bytes:
            return RequestOutcome.failure(
                request_id,
                ErrorCode.PAYLOAD_TOO_LARGE,
                f"The request is {len(body)} bytes, over the {self._config.max_request_bytes}-"
                "byte limit; it was not sent.",
            )
        reply = self._exchange("POST", SESSION_REQUESTS_PATH, body, deadline=None)
        if isinstance(reply, ErrorDetail):
            return RequestOutcome.failure(
                request_id,
                reply.code,
                f"{reply.message} The request was not confirmed: it may or may not have been "
                f"recorded. Check with: orbital-bridge propose status {request_id}",
            )
        return request_outcome(request_id, *reply, POST_RECORD_STATUSES)

    def request(self, request_id: str) -> RequestOutcome:
        """``GET /v2/session-requests/<id>``: the request's state and, once it is decided, the
        decision (an approval's signed cutoff and approval expiry). A request the host
        refused for carrying a credential it holds reads, for 24 hours, as that refusal (its
        receipt; plan R2 section 6.7)."""
        path = join_path(SESSION_REQUESTS_PATH, _request_id(request_id))
        reply = self._exchange("GET", path, deadline=None)
        if isinstance(reply, ErrorDetail):
            return RequestOutcome.failure(
                request_id,
                reply.code,
                f"{reply.message} The request's state is not confirmed. Read it again with: "
                f"orbital-bridge propose status {request_id}",
            )
        if reply[0] == 404:
            problem = self.capabilities()
            if problem is not None:
                return RequestOutcome(request_id, error=problem)
        refused = refusal_receipt(*reply, "request_id", request_id, f"request {request_id}")
        if refused is not None:
            return RequestOutcome(request_id, error=refused)
        return request_outcome(request_id, *reply, GET_RECORD_STATUSES)

    def follow(
        self,
        request_id: str,
        report: Callable[[RequestOutcome], None],
        *,
        last: RequestState | None = None,
    ) -> RequestOutcome:
        """Read the request until it is final, calling *report* with every read whose state
        differs from the one before (*last*: the state already reported), and with a read that
        fails, which ends it; returns the last read."""
        while True:
            outcome = self.request(request_id)
            state = outcome.state
            if state is None or state is not last:
                report(outcome)
                last = state
            if outcome.final:
                return outcome
            self._sleep(self._config.poll_interval_seconds)

    def withdraw(self, request_id: str, body: Mapping[str, Any]) -> RequestOutcome:
        """``POST /v2/session-requests/<id>/withdraw`` with *body* (on a thread-bound
        engagement, the attested command line)."""
        path = join_path(SESSION_REQUESTS_PATH, _request_id(request_id), WITHDRAW)
        problem = self.capabilities()
        if problem is not None:
            return RequestOutcome(request_id, error=problem)
        reply = self._exchange("POST", path, encode_json(dict(body)), deadline=None)
        if isinstance(reply, ErrorDetail):
            return RequestOutcome.failure(
                request_id,
                reply.code,
                f"{reply.message} The withdrawal was not confirmed. Read the request with: "
                f"orbital-bridge propose status {request_id}",
            )
        return request_outcome(request_id, *reply, GET_RECORD_STATUSES)

    def _forget(self, task_id: str) -> None:
        """Delete the retry record of a task read settled. The read stands whatever happens:
        a store that cannot be used is logged, and the record stays until it expires."""
        if self._retries is None:
            return
        try:
            self._retries.forget(task_id)
        except RetryStoreError as exc:
            _LOG.warning("the retry record of task %s was kept: %s", task_id, exc)

    def _learn_refusal(self, task_id: str, code: ErrorCode) -> None:
        """Mark the retry record of a task the host refused, as its receipt read showed
        (plan R2 section 6.7), unless a refusal or a changed selection is marked already. The
        read stands whatever happens: a store that cannot be used is logged."""
        if self._retries is None:
            return
        try:
            self._retries.learn_refusal(task_id, code)
        except RetryStoreError as exc:
            _LOG.warning("the retry record of task %s was not marked refused: %s", task_id, exc)

    def _whole_wait(self, wait: float) -> int:
        """The host's wait for a read, as sent: whole seconds, at most 25 (D7) and at most the
        request timeout less :data:`EVENTS_TIMEOUT_MARGIN_SECONDS`."""
        ceiling = self._config.request_timeout_seconds - EVENTS_TIMEOUT_MARGIN_SECONDS
        seconds = min(_seconds(wait, "wait"), MAX_WAIT_SECONDS, ceiling)
        # Rounded to hundredths before it is rounded down: a wait taken just after its deadline
        # was set (24.99998 s of 25) keeps its last whole second.
        return max(0, math.floor(round(seconds, 2)))

    def _read(self, path: str) -> dict[str, Any] | ErrorDetail:
        reply = self._exchange("GET", path, deadline=None)
        if isinstance(reply, ErrorDetail):
            return reply
        status, body = reply
        if status == 404:
            problem = self.capabilities()
            if problem is not None:
                return problem
        return read_document(status, body)

    def _exchange(
        self, method: str, path: str, body: bytes = b"", *, deadline: float | None
    ) -> tuple[int, bytes] | ErrorDetail:
        """One exchange, retrying transient failures with R1's exponential backoff."""
        failures = 0
        while True:
            reply = self._transport.exchange(method, path, body)
            if isinstance(reply, ErrorDetail) and reply.code is ErrorCode.UNVERIFIED_AUTH_REJECTION:
                return credential_rejection(reply, self._config.key_source)
            if not isinstance(reply, ErrorDetail) or reply.code not in RETRYABLE_CODES:
                return reply
            failures += 1
            delay = backoff_seconds(failures)
            if failures > self._config.max_retries or (
                deadline is not None and self._clock() + delay > deadline
            ):
                return reply
            self._sleep(delay)


def _request_id(value: object) -> str:
    if not isinstance(value, str) or not is_task_id(value):
        raise ValueError("request_id must be a canonical, lowercase UUID version 4")
    return value


def _texts(submission: Mapping[str, Any], *keys: str) -> list[str]:
    """The text values of *submission*'s *keys*, which the credential check reads."""
    return [value for key in keys if isinstance(value := submission.get(key), str)]


def _check_cursor(after: int) -> None:
    if isinstance(after, bool) or not isinstance(after, int) or after < 0:
        raise ValueError("after must be an integer of at least 0")


def _seconds(value: float, name: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or value < 0
    ):
        raise ValueError(f"{name} must be a non-negative number")
    return float(value)


def _follow_ends(page: EventPage, *, until_settled: bool) -> bool:
    """Whether ``follow_events`` stops after *page*: its condition is met, or the task's stream
    has ended (settled, its reports final, every event read), when the host's wait ends at once."""
    met = page.settled if until_settled else bool(page.actionable)
    ended = (
        page.settled
        and page.reports_state is not ReportsState.PENDING
        and page.next_after >= page.latest_seq
    )
    return met or ended


def _merged(ranges: list[tuple[int, int]]) -> tuple[tuple[int, int], ...]:
    """*ranges* in order, overlapping ones joined: the gaps of several pages, each once."""
    merged: list[tuple[int, int]] = []
    for first, last in sorted(ranges):
        if merged and first <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], last))
        else:
            merged.append((first, last))
    return tuple(merged)
