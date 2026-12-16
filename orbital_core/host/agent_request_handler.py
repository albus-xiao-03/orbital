"""The agent gateway's routes: R1's ``/v1/`` and the continuity-aware ``/v2/`` (R1a section 7.2).

Every request is authenticated with the open engagement's coordinator credential under R1's
scheme. ``/v1/`` documents keep R1's exact shape: an error carries an R1 code (the v2 code's
:attr:`~orbital_core.bridges.models.error_code.ErrorCode.v1_equivalent`) and nothing else, and a
record is R1's. ``/v2/`` errors add ``reason`` where a state refines the code. Codex proposes,
reads and withdraws its requests here; no route here decides one. R2 adds the registration and
the listing of Codex-side skill installations, and the read of a task's events, which may wait up
to 25 s with no lock held; a task as read carries its events summary (R2 section 7.1). Codex
replies here to a worker's question and reads the reply's receipt, which may wait the same way
(R2 sections 6.3 and 7.1).

R2 (section 6.6) bounds the requests in progress, each counted from its authentication until
its route has answered (:class:`~orbital_core.host.utils.GatewayLimiter`): 16 at once, of
which submissions, replies, and task or selection reads may take all and every other request
12, and 4 (``ORBITAL_EVENT_MAX_WAITERS``) event reads waiting per credential. A request that
finds no slot is refused at once: ``429 too_many_waiters``, or on R1's routes R1's own
``409 server_busy``. An unauthenticated request is refused ``401`` before it takes a slot.
"""

from __future__ import annotations

from collections.abc import Hashable
from typing import TYPE_CHECKING, Any, cast

from orbital_core.bridges.auth.utils import PROTOCOL_VERSION
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.event_page import (
    DEFAULT_PAGE_EVENTS,
    MAX_PAGE_EVENTS,
    MAX_WAIT_SECONDS,
    TASK_EVENTS,
)
from orbital_core.bridges.models.reply_receipt import TASK_REPLIES, ReplyRequest
from orbital_core.bridges.models.skill_installation import SkillSubmission
from orbital_core.bridges.models.task_event import PayloadTooLargeError
from orbital_core.bridges.models.task_record import TaskRecord
from orbital_core.bridges.models.task_request import TaskRequest
from orbital_core.bridges.models.task_status import TaskStatus
from orbital_core.bridges.models.utils import format_time, is_task_id
from orbital_core.bridges.server.json_request_handler import (
    JsonRequestHandler,
    Reply,
    Request,
    RequestError,
)
from orbital_core.bridges.utils import (
    CAPABILITIES_PATH,
    HEALTH_PATH,
    SELECTION_PATH,
    SERVICE_NAME,
    SESSION_REQUESTS_PATH,
    SESSIONS_PATH,
    SKILL_INSTALLATIONS_PATH,
    TASKS_PATH,
    TRANSITIONS_PATH,
    V2_TASKS_PATH,
    WITHDRAW,
    path_segments,
    task_id_from_path,
)
from orbital_core.host.authority_store import StorageUnavailableError
from orbital_core.host.session_authority import (
    MAX_EXECUTION_TIMEOUT_SECONDS,
    RequestSubmission,
    RequestWithdrawal,
    SessionAuthority,
    TaskSubmission,
)
from orbital_core.host.utils import AuthorityError, storage_refusal

if TYPE_CHECKING:
    from orbital_core.host.agent_server import AgentServer

MAX_PAGE = 500


class AgentRequestHandler(JsonRequestHandler):
    """Routes of the agent gateway."""

    @property
    def authority(self) -> SessionAuthority:
        return cast("AgentServer", self.server).authority

    def route(self, request: Request) -> Reply:
        # R2 section 6.6: the request holds one of the gateway's slots while its route works,
        # given back however the route ends; with none free it is refused at once.
        limiter = cast("AgentServer", self.server).limiter
        slot = limiter.take(reserved=_reserved(request), waiter=_waiter(request))
        if isinstance(slot, str):
            code = ErrorCode.SERVER_BUSY if _r1_route(request) else ErrorCode.TOO_MANY_WAITERS
            raise RequestError.of(code, slot)
        try:
            return self._route(request)
        finally:
            limiter.give(slot)

    def _route(self, request: Request) -> Reply:
        # R1's routes match the whole target, query included, exactly as R1 does.
        target = request.target
        if target == HEALTH_PATH:
            self.require_method(request, "GET")
            # R1's body, as bridges/server/utils.health_document builds it: section 9 keeps
            # the host off every server module but json_request_handler.
            return Reply(200, {"service": SERVICE_NAME, "protocol_version": PROTOCOL_VERSION})
        if target == TASKS_PATH:
            self.require_method(request, "POST")
            return self._submit_v1(request)
        v1_task = task_id_from_path(target)
        if v1_task is not None:
            self.require_method(request, "GET")
            return self._status_v1(v1_task)
        try:
            return self._route_v2(request)
        except AuthorityError as exc:
            raise RequestError.of(
                exc.code, exc.message, task_id=exc.task_id, extra=exc.extra()
            ) from None
        except StorageUnavailableError as exc:
            refused = storage_refusal(exc)
            raise RequestError.of(refused.code, refused.message) from None

    def _route_v2(self, request: Request) -> Reply:
        path = request.path
        authority = self.authority
        if path == CAPABILITIES_PATH:
            self.require_method(request, "GET")
            return Reply(200, authority.capabilities())
        if path == SELECTION_PATH:
            self.require_method(request, "GET")
            return Reply(200, authority.snapshot().to_dict())
        if path == SESSIONS_PATH:
            self.require_method(request, "GET")
            return Reply(200, authority.sessions_document())
        if path == TRANSITIONS_PATH:
            self.require_method(request, "GET")
            after = request.query_int("after", 0, minimum=0, maximum=2**53)
            limit = request.query_int("limit", 100, minimum=1, maximum=MAX_PAGE)
            return Reply(200, authority.transitions_document(after, limit))
        if path == V2_TASKS_PATH:
            self.require_method(request, "POST")
            try:
                submission = TaskSubmission.from_dict(request.json())
            except ValueError as exc:
                raise RequestError(
                    400, ErrorCode.INVALID_REQUEST, f"Invalid task request: {exc}."
                ) from None
            record, created = authority.submit_task(submission, request.key)
            return Reply(202 if created else 200, authority.with_events(record).to_dict())
        if path == SKILL_INSTALLATIONS_PATH:
            return self._skill_installations(request)
        task = path_segments(path, V2_TASKS_PATH + "/")
        if task is not None and (len(task) == 1 or task[1:] == (TASK_EVENTS,)):
            self.require_method(request, "GET")
            if not is_task_id(task[0]):
                raise RequestError(
                    400,
                    ErrorCode.INVALID_REQUEST,
                    "The task id in the path is not a canonical, lowercase UUID version 4.",
                )
            if len(task) == 2:
                return Reply(200, self._events(request, task[0]))
            return Reply(200, authority.task_document(task[0]))
        if task is not None and len(task) in (2, 3) and task[1] == TASK_REPLIES:
            return self._replies(request, task)
        return self._route_requests(request)

    def _events(self, request: Request, task_id: str) -> dict[str, Any]:
        """R2 section 7.1: a page of the task's events after ``after``, waiting up to ``wait``
        seconds for an actionable event, a full page or the settled task's reports. It is the
        coordinator's read: the host records when it first served each question on the page
        (R2 section 6.3)."""
        return self.authority.events_document(
            task_id,
            after=request.query_int("after", 0, minimum=0, maximum=2**53),
            limit=request.query_int(
                "limit", DEFAULT_PAGE_EVENTS, minimum=1, maximum=MAX_PAGE_EVENTS
            ),
            wait=request.query_int("wait", 0, minimum=0, maximum=MAX_WAIT_SECONDS),
            coordinator=True,
        )

    def _replies(self, request: Request, segments: tuple[str, ...]) -> Reply:
        """R2 sections 6.3 and 7.1: ``POST /v2/tasks/<id>/replies`` sends a reply to a worker's
        question (``202`` accepted now, ``200`` the original's receipt); ``GET
        /v2/tasks/<id>/replies/<reply_id>`` reads its receipt, waiting up to ``wait`` seconds
        for it to change."""
        task_id = _path_id(segments[0], "task")
        if len(segments) == 2:
            self.require_method(request, "POST")
            try:
                reply = ReplyRequest.from_dict(request.json())
            except PayloadTooLargeError as exc:
                raise RequestError.of(
                    ErrorCode.PAYLOAD_TOO_LARGE, f"The reply is too large: {exc}.", task_id=task_id
                ) from None
            except ValueError as exc:
                raise RequestError(
                    400, ErrorCode.INVALID_REQUEST, f"Invalid reply: {exc}.", task_id=task_id
                ) from None
            status, document = self.authority.submit_reply(task_id, reply, request.key)
            return Reply(status, document)
        self.require_method(request, "GET")
        reply_id = _path_id(segments[2], "reply")
        wait = request.query_int("wait", 0, minimum=0, maximum=MAX_WAIT_SECONDS)
        return Reply(200, self.authority.reply_document(task_id, reply_id, wait=wait))

    def _skill_installations(self, request: Request) -> Reply:
        """R2 section 7.1: register a Codex installation for the engagement (201 new, 200
        identical) or list its registrations; no attestation, as it acts for no thread."""
        authority = self.authority
        if request.method == "GET":
            return Reply(200, authority.skills_document(request.key))
        self.require_method(request, "POST")
        try:
            submission = SkillSubmission.from_dict(request.json())
        except ValueError as exc:
            raise RequestError(
                400, ErrorCode.INVALID_REQUEST, f"Invalid skill installation: {exc}."
            ) from None
        answer, created = authority.register_skill(submission, request.key)
        return Reply(201 if created else 200, answer)

    def _route_requests(self, request: Request) -> Reply:
        """Codex's requests (section 7.2): propose, read and withdraw; no route here decides
        one (your decisions come only through the operator socket)."""
        path = request.path
        authority = self.authority
        if path == SESSION_REQUESTS_PATH:
            self.require_method(request, "POST")
            try:
                submission = RequestSubmission.from_dict(request.json())
            except ValueError as exc:
                raise RequestError(
                    400, ErrorCode.INVALID_REQUEST, f"Invalid session request: {exc}."
                ) from None
            answer, created = authority.propose_request(submission, request.key)
            return Reply(202 if created else 200, answer)
        found = path_segments(path, SESSION_REQUESTS_PATH + "/")
        if found is not None and len(found) == 1:
            self.require_method(request, "GET")
            return Reply(200, authority.request_status(_request_id(found[0])))
        if found is not None and len(found) == 2 and found[1] == WITHDRAW:
            self.require_method(request, "POST")
            try:
                withdrawal = RequestWithdrawal.from_dict(_request_id(found[0]), request.json())
            except ValueError as exc:
                raise RequestError(
                    400, ErrorCode.INVALID_REQUEST, f"Invalid withdrawal: {exc}."
                ) from None
            return Reply(200, authority.withdraw_request(withdrawal, request.key))
        raise self.unknown_route(request)

    # --- R1's routes ----------------------------------------------------------------------

    def _submit_v1(self, request: Request) -> Reply:
        try:
            task = TaskRequest.from_dict(request.json())
        except RequestError:
            raise
        except ValueError as exc:
            raise RequestError(
                400, ErrorCode.INVALID_REQUEST, f"Invalid task request: {exc}."
            ) from None
        if task.execution_timeout_seconds > MAX_EXECUTION_TIMEOUT_SECONDS:
            raise RequestError(
                400,
                ErrorCode.INVALID_REQUEST,
                "execution_timeout_seconds exceeds this server's maximum of "
                f"{MAX_EXECUTION_TIMEOUT_SECONDS} s.",
                task_id=task.task_id,
            )
        submission = TaskSubmission(
            task_id=task.task_id,
            prompt=task.prompt,
            execution_timeout_seconds=task.execution_timeout_seconds,
            api=1,
        )
        try:
            record, created = self.authority.submit_task(submission, request.key)
        except AuthorityError as exc:
            raise _v1_error(exc) from None
        except StorageUnavailableError as exc:
            raise _v1_error(storage_refusal(exc, task_id=task.task_id)) from None
        return _v1_record(record, 202 if created else 200)

    def _status_v1(self, task_id: str) -> Reply:
        if not is_task_id(task_id):
            raise RequestError(
                400,
                ErrorCode.INVALID_REQUEST,
                "The task id in the path is not a canonical, lowercase UUID version 4.",
            )
        record = self.authority.store.task(task_id)
        if record is None:
            started = format_time(self.authority.epoch.started_at)
            raise RequestError(
                404,
                ErrorCode.UNKNOWN_TASK,
                f"This server instance, started at {started}, has no record of task "
                f"{task_id}. If the task was submitted before then, the server has restarted "
                f"since and the bridge does not know its outcome.",
                task_id=task_id,
            )
        if record.response_pruned:
            # R1's retention answer: a v1 record is kept whole or not at all (section 7.7).
            raise RequestError(
                404,
                ErrorCode.UNKNOWN_TASK,
                f"This server instance no longer retains the result of task {task_id}; it keeps "
                f"the {self.authority.retained_tasks} most recent finished results.",
                task_id=task_id,
            )
        return _v1_record(record, 200)


def _path_id(value: str, what: str) -> str:
    if not is_task_id(value):
        raise RequestError(
            400,
            ErrorCode.INVALID_REQUEST,
            f"The {what} id in the path is not a canonical, lowercase UUID version 4.",
        )
    return value


def _request_id(value: str) -> str:
    if not is_task_id(value):
        raise RequestError(
            400,
            ErrorCode.INVALID_REQUEST,
            "The request id in the path is not a canonical, lowercase UUID version 4.",
        )
    return value


def _r1_route(request: Request) -> bool:
    """Whether *request* is to one of R1's routes, matched as :meth:`AgentRequestHandler._route`
    matches them (the whole target): a refusal there is R1's ``409 server_busy``, R1 having no
    ``too_many_waiters`` (whose R1 equivalent, ``invalid_request``, would misstate it)."""
    target = request.target
    return target in (HEALTH_PATH, TASKS_PATH) or task_id_from_path(target) is not None


def _reserved(request: Request) -> bool:
    """Whether *request* may take the gateway's last four slots (R2 section 6.6): a submission
    (``POST /v2/tasks``, ``POST /v2/session-requests``, R1's ``POST /v1/tasks``), a reply
    (``POST /v2/tasks/<id>/replies``), or a task or selection read (``GET /v2/tasks/<id>``,
    R1's ``GET /v1/tasks/<id>``, ``GET /v2/selection``). A receipt read, which may wait, is
    general."""
    method, path = request.method, request.path
    task = path_segments(path, V2_TASKS_PATH + "/")
    if method == "POST":
        if request.target == TASKS_PATH or path in (V2_TASKS_PATH, SESSION_REQUESTS_PATH):
            return True
        return task is not None and task[1:] == (TASK_REPLIES,)
    if method == "GET":
        if path == SELECTION_PATH or task_id_from_path(request.target) is not None:
            return True
        return task is not None and len(task) == 1
    return False


def _waiter(request: Request) -> Hashable | None:
    """The credential an event read that will wait counts against (R2 section 6.6): the key
    that verified ``GET /v2/tasks/<id>/events`` with one valid ``wait`` from 1 to 25 s;
    ``None`` for any other request, one the route refuses included."""
    if request.method != "GET":
        return None
    task = path_segments(request.path, V2_TASKS_PATH + "/")
    if task is None or task[1:] != (TASK_EVENTS,):
        return None
    waits = request.query_values("wait")
    if len(waits) != 1 or not (waits[0].isascii() and waits[0].isdigit()):
        return None
    if not 0 < int(waits[0]) <= MAX_WAIT_SECONDS:
        return None
    return request.key


def _v1_record(record: TaskRecord, status: int) -> Reply:
    """A retained record as R1's server answered it (section 7.7). An unknown outcome has no R1
    record: a verified ``500 server_error``, which R1's client reports as the server's error."""
    if record.status is TaskStatus.COMMUNICATION_ERROR:
        found = record.error
        reason = "nothing establishes it" if found is None else found.message
        code = ErrorCode.OUTCOME_UNKNOWN if found is None else found.code
        raise RequestError(
            500,
            ErrorCode.SERVER_ERROR,
            f"The outcome of task {record.task_id} is unknown: {reason} (v2 code {code.value}).",
            task_id=record.task_id,
        )
    return Reply(status, record.to_v1_result().to_dict())


def _v1_error(exc: AuthorityError) -> RequestError:
    """A refusal in R1's terms: its R1 code, that code's status, and no v2 fields."""
    code = exc.code.v1_equivalent
    status = code.http_status
    return RequestError(500 if status is None else status, code, exc.message, task_id=exc.task_id)
