"""Machine-readable error codes, each belonging to exactly one status category."""

from __future__ import annotations

from enum import StrEnum
from typing import assert_never

from orbital_core.bridges.models.task_status import TaskStatus


class ErrorCode(StrEnum):
    """Stable error codes. A result's error code must belong to the result's status.

    See :attr:`category` for the status each code belongs to. The R1 codes (:attr:`is_v1`) are
    the only ones a ``/v1/`` route ever carries; every other code is a ``/v2/`` code, and
    :attr:`v1_equivalent` gives the R1 code a ``/v1/`` route shows instead (R1a section 7.7).
    """

    # rejected: the request was refused before execution
    UNAUTHORIZED = "unauthorized"
    INVALID_REQUEST = "invalid_request"
    PAYLOAD_TOO_LARGE = "payload_too_large"
    SERVER_BUSY = "server_busy"
    TASK_ID_CONFLICT = "task_id_conflict"
    # rejected, v2: engagement, thread and selection state
    NO_ENGAGEMENT = "no_engagement"
    ENGAGEMENT_EXISTS = "engagement_exists"
    ENGAGEMENT_MISMATCH = "engagement_mismatch"
    CODEX_THREAD_MISMATCH = "codex_thread_mismatch"
    ATTESTATION_MISSING = "attestation_missing"
    NO_SELECTION = "no_selection"
    STALE_SELECTION = "stale_selection"
    SELECTION_HELD = "selection_held"
    TRANSITION_PENDING = "transition_pending"
    AUTHORITY_REVOKED = "authority_revoked"
    INPUT_RESERVED_PREFIX = "input_reserved_prefix"
    # rejected, v2: requests and decisions
    REQUEST_PENDING = "request_pending"
    REQUEST_NOT_PENDING = "request_not_pending"
    REQUEST_ID_CONFLICT = "request_id_conflict"
    REQUEST_NOT_FOUND = "request_not_found"
    SESSION_NOT_FOUND = "session_not_found"
    TRANSITION_NOT_FOUND = "transition_not_found"
    HOLD_NOT_FOUND = "hold_not_found"
    DECISION_UNSUPPORTED = "decision_unsupported"
    DECISION_INVALID = "decision_invalid"
    DECISION_MISMATCH = "decision_mismatch"
    DECISION_SIGNATURE_INVALID = "decision_signature_invalid"
    DECISION_EXPIRED = "decision_expired"
    STALE_DECISION = "stale_decision"
    EPOCH_SUPERSEDED = "epoch_superseded"
    CUTOFF_PASSED = "cutoff_passed"
    DEADLINE_PASSED = "deadline_passed"
    EXTENSION_PENDING = "extension_pending"
    # rejected, v2: the host's components and their preconditions
    STORAGE_UNAVAILABLE = "storage_unavailable"
    EXECUTOR_UNREACHABLE = "executor_unreachable"
    LAUNCHER_UNREACHABLE = "launcher_unreachable"
    RELAY_UNREACHABLE = "relay_unreachable"
    RELEASE_GATE_UNQUALIFIED = "release_gate_unqualified"
    TIME_BOUND_UNAVAILABLE = "time_bound_unavailable"
    CREDENTIAL_NOT_SUBSCRIPTION = "credential_not_subscription"
    DISPATCH_CONSUMED = "dispatch_consumed"
    CAPABILITY_MISSING = "capability_missing"
    # rejected, v2 (R2): skill installations
    SKILL_INSTALLATION_CONFLICT = "skill_installation_conflict"
    # rejected, v2 and the worker socket (R2): events, replies and receipts, the
    # reporting capability and its speaker, the bounds, cursors, follow-ups and the
    # credential guard (section 6.8); defined together, raised by the phase that
    # delivers each command
    EVENT_ID_CONFLICT = "event_id_conflict"
    REPLY_ID_CONFLICT = "reply_id_conflict"
    RATE_LIMITED = "rate_limited"
    PROGRESS_QUOTA_EXHAUSTED = "progress_quota_exhausted"
    QUESTION_QUOTA_EXHAUSTED = "question_quota_exhausted"
    BLOCKER_QUOTA_EXHAUSTED = "blocker_quota_exhausted"
    HANDOFF_QUOTA_EXHAUSTED = "handoff_quota_exhausted"
    STATEMENT_QUOTA_EXHAUSTED = "statement_quota_exhausted"
    TOO_MANY_WAITERS = "too_many_waiters"
    CAPABILITY_INVALID = "capability_invalid"
    CAPABILITY_EXPIRED = "capability_expired"
    WRONG_TASK = "wrong_task"
    WRONG_TURN = "wrong_turn"
    CURSOR_EXPIRED = "cursor_expired"
    TASK_SETTLED = "task_settled"
    FOLLOW_UP_NOT_SETTLED = "follow_up_not_settled"
    QUESTION_ANSWERED = "question_answered"
    REPLY_OUTCOME_UNKNOWN = "reply_outcome_unknown"
    QUESTION_NOT_FOUND = "question_not_found"
    REPLY_NOT_FOUND = "reply_not_found"
    PAYLOAD_CONTAINS_CREDENTIAL = "payload_contains_credential"
    # rejected, v2 (R2): delegate --resend checked against its retry record; client only
    RESEND_MISMATCH = "resend_mismatch"
    RESEND_STALE = "resend_stale"
    # rejected, v2 (R3): the relay keeps its TUI on thread C, and an answer to a Codex request
    # holds only for the occurrence, and the pending set, it was given for (R3 7.1, 7.2)
    THREAD_CHANGE_REFUSED = "thread_change_refused"
    STALE_REQUEST = "stale_request"
    STALE_PENDING = "stale_pending"
    # rejected, v2 (R3 section 5.4): a delegation in interactive mode needs a live and ready
    # terminal with Codex as its writer, and nothing falls back to headless
    TERMINAL_UNAVAILABLE = "terminal_unavailable"
    TERMINAL_NOT_READY = "terminal_not_ready"
    HUMAN_IN_CONTROL = "human_in_control"
    # communication_error: no authoritative answer was obtained; the outcome is unknown
    CONNECTION_FAILED = "connection_failed"
    CONNECTION_INTERRUPTED = "connection_interrupted"
    REQUEST_TIMEOUT = "request_timeout"
    GATEWAY_ERROR = "gateway_error"
    NETWORK_POLICY_BLOCKED = "network_policy_blocked"
    UNVERIFIED_AUTH_REJECTION = "unverified_auth_rejection"
    RESPONSE_UNVERIFIED = "response_unverified"
    INVALID_RESPONSE = "invalid_response"
    UNKNOWN_TASK = "unknown_task"
    SERVER_ERROR = "server_error"
    OUTCOME_UNKNOWN = "outcome_unknown"
    # failed: the Claude Code process ended without reporting success, or never started
    CLAUDE_ERROR = "claude_error"
    EXECUTOR_FAILED = "executor_failed"
    EXECUTOR_UNAVAILABLE = "executor_unavailable"
    INVALID_EXECUTOR_OUTPUT = "invalid_executor_output"
    EXECUTION_CANCELLED = "execution_cancelled"
    INTERNAL_ERROR = "internal_error"
    # failed, v2: evidence of section 6.5 and the launcher's refusals after acceptance
    SESSION_UNAVAILABLE = "session_unavailable"
    SESSION_MISMATCH = "session_mismatch"
    NOT_STARTED = "not_started"
    EXECUTION_INTERRUPTED = "execution_interrupted"
    CONTEXT_CHANGED = "context_changed"
    CONTEXT_SHADOWED = "context_shadowed"
    CONTEXT_CHANGED_AFTER_RELEASE = "context_changed_after_release"
    HISTORY_MISMATCH = "history_mismatch"
    SESSION_CHANGE_UNAUTHORIZED = "session_change_unauthorized"
    CONFIG_CHANGED = "config_changed"
    TIME_BOUND_LOST = "time_bound_lost"
    # failed, v2 (R2): the launcher's hash check of the worker skill before a launch
    SKILL_FILES_CHANGED = "skill_files_changed"
    # timed_out: the execution deadline was reached and termination was confirmed
    EXECUTION_TIMEOUT = "execution_timeout"
    # running: the client stopped waiting; the task was not confirmed finished
    WAIT_DEADLINE_REACHED = "wait_deadline_reached"

    @property
    def category(self) -> TaskStatus:
        """The status that a result carrying this code must have."""
        match self:
            case (
                ErrorCode.UNAUTHORIZED
                | ErrorCode.INVALID_REQUEST
                | ErrorCode.PAYLOAD_TOO_LARGE
                | ErrorCode.SERVER_BUSY
                | ErrorCode.TASK_ID_CONFLICT
                | ErrorCode.NO_ENGAGEMENT
                | ErrorCode.ENGAGEMENT_EXISTS
                | ErrorCode.ENGAGEMENT_MISMATCH
                | ErrorCode.CODEX_THREAD_MISMATCH
                | ErrorCode.ATTESTATION_MISSING
                | ErrorCode.NO_SELECTION
                | ErrorCode.STALE_SELECTION
                | ErrorCode.SELECTION_HELD
                | ErrorCode.TRANSITION_PENDING
                | ErrorCode.AUTHORITY_REVOKED
                | ErrorCode.INPUT_RESERVED_PREFIX
                | ErrorCode.REQUEST_PENDING
                | ErrorCode.REQUEST_NOT_PENDING
                | ErrorCode.REQUEST_ID_CONFLICT
                | ErrorCode.REQUEST_NOT_FOUND
                | ErrorCode.SESSION_NOT_FOUND
                | ErrorCode.TRANSITION_NOT_FOUND
                | ErrorCode.HOLD_NOT_FOUND
                | ErrorCode.DECISION_UNSUPPORTED
                | ErrorCode.DECISION_INVALID
                | ErrorCode.DECISION_MISMATCH
                | ErrorCode.DECISION_SIGNATURE_INVALID
                | ErrorCode.DECISION_EXPIRED
                | ErrorCode.STALE_DECISION
                | ErrorCode.EPOCH_SUPERSEDED
                | ErrorCode.CUTOFF_PASSED
                | ErrorCode.DEADLINE_PASSED
                | ErrorCode.EXTENSION_PENDING
                | ErrorCode.STORAGE_UNAVAILABLE
                | ErrorCode.EXECUTOR_UNREACHABLE
                | ErrorCode.LAUNCHER_UNREACHABLE
                | ErrorCode.RELAY_UNREACHABLE
                | ErrorCode.RELEASE_GATE_UNQUALIFIED
                | ErrorCode.TIME_BOUND_UNAVAILABLE
                | ErrorCode.CREDENTIAL_NOT_SUBSCRIPTION
                | ErrorCode.DISPATCH_CONSUMED
                | ErrorCode.CAPABILITY_MISSING
                | ErrorCode.SKILL_INSTALLATION_CONFLICT
                | ErrorCode.EVENT_ID_CONFLICT
                | ErrorCode.REPLY_ID_CONFLICT
                | ErrorCode.RATE_LIMITED
                | ErrorCode.PROGRESS_QUOTA_EXHAUSTED
                | ErrorCode.QUESTION_QUOTA_EXHAUSTED
                | ErrorCode.BLOCKER_QUOTA_EXHAUSTED
                | ErrorCode.HANDOFF_QUOTA_EXHAUSTED
                | ErrorCode.STATEMENT_QUOTA_EXHAUSTED
                | ErrorCode.TOO_MANY_WAITERS
                | ErrorCode.CAPABILITY_INVALID
                | ErrorCode.CAPABILITY_EXPIRED
                | ErrorCode.WRONG_TASK
                | ErrorCode.WRONG_TURN
                | ErrorCode.CURSOR_EXPIRED
                | ErrorCode.TASK_SETTLED
                | ErrorCode.FOLLOW_UP_NOT_SETTLED
                | ErrorCode.QUESTION_ANSWERED
                | ErrorCode.REPLY_OUTCOME_UNKNOWN
                | ErrorCode.QUESTION_NOT_FOUND
                | ErrorCode.REPLY_NOT_FOUND
                | ErrorCode.PAYLOAD_CONTAINS_CREDENTIAL
                | ErrorCode.RESEND_MISMATCH
                | ErrorCode.RESEND_STALE
                | ErrorCode.THREAD_CHANGE_REFUSED
                | ErrorCode.STALE_REQUEST
                | ErrorCode.STALE_PENDING
                | ErrorCode.TERMINAL_UNAVAILABLE
                | ErrorCode.TERMINAL_NOT_READY
                | ErrorCode.HUMAN_IN_CONTROL
            ):
                return TaskStatus.REJECTED
            case (
                ErrorCode.CONNECTION_FAILED
                | ErrorCode.CONNECTION_INTERRUPTED
                | ErrorCode.REQUEST_TIMEOUT
                | ErrorCode.GATEWAY_ERROR
                | ErrorCode.NETWORK_POLICY_BLOCKED
                | ErrorCode.UNVERIFIED_AUTH_REJECTION
                | ErrorCode.RESPONSE_UNVERIFIED
                | ErrorCode.INVALID_RESPONSE
                | ErrorCode.UNKNOWN_TASK
                | ErrorCode.SERVER_ERROR
                | ErrorCode.OUTCOME_UNKNOWN
            ):
                return TaskStatus.COMMUNICATION_ERROR
            case (
                ErrorCode.CLAUDE_ERROR
                | ErrorCode.EXECUTOR_FAILED
                | ErrorCode.EXECUTOR_UNAVAILABLE
                | ErrorCode.INVALID_EXECUTOR_OUTPUT
                | ErrorCode.EXECUTION_CANCELLED
                | ErrorCode.INTERNAL_ERROR
                | ErrorCode.SESSION_UNAVAILABLE
                | ErrorCode.SESSION_MISMATCH
                | ErrorCode.NOT_STARTED
                | ErrorCode.EXECUTION_INTERRUPTED
                | ErrorCode.CONTEXT_CHANGED
                | ErrorCode.CONTEXT_SHADOWED
                | ErrorCode.CONTEXT_CHANGED_AFTER_RELEASE
                | ErrorCode.HISTORY_MISMATCH
                | ErrorCode.SESSION_CHANGE_UNAUTHORIZED
                | ErrorCode.CONFIG_CHANGED
                | ErrorCode.TIME_BOUND_LOST
                | ErrorCode.SKILL_FILES_CHANGED
            ):
                return TaskStatus.FAILED
            case ErrorCode.EXECUTION_TIMEOUT:
                return TaskStatus.TIMED_OUT
            case ErrorCode.WAIT_DEADLINE_REACHED:
                return TaskStatus.RUNNING
            case _:
                assert_never(self)

    @property
    def http_status(self) -> int | None:
        """The HTTP status a server answers with this code, or ``None`` for a code only a
        client reports (a transport failure, ``capability_missing``) or only a task record
        carries (its outcome)."""
        return _HTTP_STATUS.get(self)

    @property
    def is_v1(self) -> bool:
        """``True`` for the codes of R1's wire contract, the only ones ``/v1/`` routes carry."""
        return self in _V1_CODES

    @property
    def v1_equivalent(self) -> ErrorCode:
        """The R1 code a ``/v1/`` route shows for this code (R1a section 7.7).

        ``outcome_unknown`` becomes a verified ``server_error``; a failure only v2 can name
        becomes ``executor_failed``, except ``execution_interrupted``, which is
        ``internal_error``; a v2 refusal of the selection's or the terminal's state becomes
        ``server_busy`` and any other v2 refusal ``invalid_request``.
        """
        if self.is_v1:
            return self
        match self.category:
            case TaskStatus.COMMUNICATION_ERROR:
                return ErrorCode.SERVER_ERROR
            case TaskStatus.FAILED:
                if self is ErrorCode.EXECUTION_INTERRUPTED:
                    return ErrorCode.INTERNAL_ERROR
                return ErrorCode.EXECUTOR_FAILED
            case TaskStatus.REJECTED:
                if self in _V1_BUSY_CODES:
                    return ErrorCode.SERVER_BUSY
                return ErrorCode.INVALID_REQUEST
            case _:  # every timed_out and running code is an R1 code
                raise AssertionError(f"{self} has no v1 equivalent")


_V1_CODES = frozenset(
    {
        ErrorCode.UNAUTHORIZED,
        ErrorCode.INVALID_REQUEST,
        ErrorCode.PAYLOAD_TOO_LARGE,
        ErrorCode.SERVER_BUSY,
        ErrorCode.TASK_ID_CONFLICT,
        ErrorCode.CONNECTION_FAILED,
        ErrorCode.CONNECTION_INTERRUPTED,
        ErrorCode.REQUEST_TIMEOUT,
        ErrorCode.GATEWAY_ERROR,
        ErrorCode.NETWORK_POLICY_BLOCKED,
        ErrorCode.UNVERIFIED_AUTH_REJECTION,
        ErrorCode.RESPONSE_UNVERIFIED,
        ErrorCode.INVALID_RESPONSE,
        ErrorCode.UNKNOWN_TASK,
        ErrorCode.SERVER_ERROR,
        ErrorCode.CLAUDE_ERROR,
        ErrorCode.EXECUTOR_FAILED,
        ErrorCode.EXECUTOR_UNAVAILABLE,
        ErrorCode.INVALID_EXECUTOR_OUTPUT,
        ErrorCode.EXECUTION_CANCELLED,
        ErrorCode.INTERNAL_ERROR,
        ErrorCode.EXECUTION_TIMEOUT,
        ErrorCode.WAIT_DEADLINE_REACHED,
    }
)

_V1_BUSY_CODES = frozenset(
    {
        ErrorCode.NO_SELECTION,
        ErrorCode.SELECTION_HELD,
        ErrorCode.TRANSITION_PENDING,
        ErrorCode.STORAGE_UNAVAILABLE,
        ErrorCode.EXECUTOR_UNREACHABLE,
        ErrorCode.LAUNCHER_UNREACHABLE,
        ErrorCode.RELAY_UNREACHABLE,
        ErrorCode.RELEASE_GATE_UNQUALIFIED,
        ErrorCode.TIME_BOUND_UNAVAILABLE,
        ErrorCode.TERMINAL_UNAVAILABLE,
        ErrorCode.TERMINAL_NOT_READY,
        ErrorCode.HUMAN_IN_CONTROL,
    }
)


# R1's server answers (as R1's handler sends them), revision 2's table (R1a section 6.6 there),
# revision 9's additions and R2's (R2 section 6.8): 400 malformed or mismatched content, 401 a
# missing, unknown or expired credential or capability, 403 an authority that does not hold,
# 404 an unknown id, 409 a state that refuses the request, 410 a cursor whose events are gone,
# 413 a body over its bound, 429 a rate, quota or waiter bound reached, 503 a dependency that
# is unavailable, so nothing was done. R3's relay and terminal codes are states that refuse a
# request (409).
_HTTP_STATUS: dict[ErrorCode, int] = {
    ErrorCode.INVALID_REQUEST: 400,
    ErrorCode.UNAUTHORIZED: 401,
    ErrorCode.PAYLOAD_TOO_LARGE: 413,
    ErrorCode.SERVER_BUSY: 409,
    ErrorCode.TASK_ID_CONFLICT: 409,
    ErrorCode.UNKNOWN_TASK: 404,
    ErrorCode.SERVER_ERROR: 500,
    ErrorCode.DECISION_MISMATCH: 400,
    ErrorCode.DECISION_INVALID: 400,
    ErrorCode.DECISION_UNSUPPORTED: 400,
    ErrorCode.INPUT_RESERVED_PREFIX: 400,
    ErrorCode.ATTESTATION_MISSING: 403,
    ErrorCode.DECISION_SIGNATURE_INVALID: 403,
    ErrorCode.AUTHORITY_REVOKED: 403,
    ErrorCode.REQUEST_NOT_FOUND: 404,
    ErrorCode.SESSION_NOT_FOUND: 404,
    ErrorCode.TRANSITION_NOT_FOUND: 404,
    ErrorCode.HOLD_NOT_FOUND: 404,
    ErrorCode.NO_ENGAGEMENT: 409,
    ErrorCode.ENGAGEMENT_EXISTS: 409,
    ErrorCode.ENGAGEMENT_MISMATCH: 409,
    ErrorCode.CODEX_THREAD_MISMATCH: 409,
    ErrorCode.NO_SELECTION: 409,
    ErrorCode.STALE_SELECTION: 409,
    ErrorCode.SELECTION_HELD: 409,
    ErrorCode.TRANSITION_PENDING: 409,
    ErrorCode.REQUEST_PENDING: 409,
    ErrorCode.REQUEST_NOT_PENDING: 409,
    ErrorCode.REQUEST_ID_CONFLICT: 409,
    ErrorCode.DECISION_EXPIRED: 409,
    ErrorCode.STALE_DECISION: 409,
    ErrorCode.EPOCH_SUPERSEDED: 409,
    ErrorCode.CUTOFF_PASSED: 409,
    ErrorCode.DEADLINE_PASSED: 409,
    ErrorCode.EXTENSION_PENDING: 409,
    ErrorCode.RELEASE_GATE_UNQUALIFIED: 409,
    ErrorCode.CREDENTIAL_NOT_SUBSCRIPTION: 409,
    ErrorCode.DISPATCH_CONSUMED: 409,
    ErrorCode.SKILL_INSTALLATION_CONFLICT: 409,
    ErrorCode.EVENT_ID_CONFLICT: 409,
    ErrorCode.REPLY_ID_CONFLICT: 409,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.PROGRESS_QUOTA_EXHAUSTED: 429,
    ErrorCode.QUESTION_QUOTA_EXHAUSTED: 429,
    ErrorCode.BLOCKER_QUOTA_EXHAUSTED: 429,
    ErrorCode.HANDOFF_QUOTA_EXHAUSTED: 429,
    ErrorCode.STATEMENT_QUOTA_EXHAUSTED: 429,
    ErrorCode.TOO_MANY_WAITERS: 429,
    ErrorCode.CAPABILITY_INVALID: 401,
    ErrorCode.CAPABILITY_EXPIRED: 401,
    ErrorCode.WRONG_TASK: 403,
    ErrorCode.WRONG_TURN: 403,
    ErrorCode.CURSOR_EXPIRED: 410,
    ErrorCode.TASK_SETTLED: 409,
    ErrorCode.FOLLOW_UP_NOT_SETTLED: 409,
    ErrorCode.QUESTION_ANSWERED: 409,
    ErrorCode.REPLY_OUTCOME_UNKNOWN: 409,
    ErrorCode.QUESTION_NOT_FOUND: 404,
    ErrorCode.REPLY_NOT_FOUND: 404,
    ErrorCode.PAYLOAD_CONTAINS_CREDENTIAL: 400,
    ErrorCode.STORAGE_UNAVAILABLE: 503,
    ErrorCode.EXECUTOR_UNREACHABLE: 503,
    ErrorCode.LAUNCHER_UNREACHABLE: 503,
    ErrorCode.RELAY_UNREACHABLE: 503,
    ErrorCode.TIME_BOUND_UNAVAILABLE: 503,
    ErrorCode.THREAD_CHANGE_REFUSED: 409,
    ErrorCode.STALE_REQUEST: 409,
    ErrorCode.STALE_PENDING: 409,
    ErrorCode.TERMINAL_UNAVAILABLE: 409,
    ErrorCode.TERMINAL_NOT_READY: 409,
    ErrorCode.HUMAN_IN_CONTROL: 409,
}
