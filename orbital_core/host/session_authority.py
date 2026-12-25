"""The host's authority over engagements, selections, decisions and tasks (R1a sections 6 to 8).

Every change happens under one lock and in one store transaction: the validation and intake of a
task or a request, the recording and application of a decision, the closing of a transition or a
hold. Nothing holds the lock while it waits on another component: an attested command's
attestation is fetched from the relay before the lock is taken (section 8.1, step 1.4), the
launcher's account of a session's context before a document is rendered (section 6.4), and a
decision's signature is verified before the state checks that need the lock (section 8.3). A
refusal is an :class:`AuthorityError` whose code carries its HTTP status; a refused request
records nothing but the content-free receipts R2 keeps (below).

Codex's requests (``create_and_select`` and ``switch``) are validated and recorded with their next
input, a create reserving its fresh session's id; one is open at a time, and it closes on your
answer, its withdrawal, its expiry or a change of the selection it starts from (sections 6.3 and
8.3). Decisions applied here: ``engagement_create``, ``engagement_close``, ``credential_rotate``,
the denial of a request, the consumption of an approved ``select_existing``, ``create``,
``create_and_select`` or ``switch`` (its event 1: the transition is recorded at
``decision_verified``, a fresh target's id reserved; :class:`TransitionCoordinator` carries
it from there to its commit or its closure, section 8.4), ``cancel_deferred`` (a transition
still waiting for the authority to end A), ``recover_resolve`` (an ``activation_uncertain``
hold, discarded) and ``extend_deadline`` (a running task's deadline, carried to the launcher
and the exec service by a thread of its own, section 6.6). A task is validated and taken in
(its attestation consumed and bound to it); its dispatcher then
carries it through its capacity step, its commitment, the executor's ``open_tools`` and the
launcher's ``open_dispatch`` and ``start``, follows the launcher's record to its settlement,
closes the dispatch at both and releases the slot once termination is verified (sections 8.1 and
8.2).

R2's skill registrations (R2 sections 7.1, 7.2 and 8.1; :class:`SkillRegistry`): the engagement's
worker skill is registered from the launcher's answer to ``register_engagement`` when the
engagement is created, when the launcher link connects, and before any document is generated if
it is not yet; every document creating or selecting a session lists it in ``context.skills``.
Codex installations are registered through the agent gateway, and an external worker installation
you enrol through the operator socket.

R2's task events (R2 sections 6.1 and 6.2; :class:`EventLog`, owned here as the registry is):
every task the store writes passes the log's observer, which appends its lifecycle events in the
same transaction; the dispatch follower appends ``session_verified`` when the launcher's ``init``
shows the granted session; the executor's streams are ingested under the authority's lock, which
every task writer takes first; and a task as read carries its events summary, computed then and
never stored.

R2's replies (R2 section 6.3; :meth:`SessionAuthority.submit_reply`): a reply is looked up first
by its id, a duplicate returning the original's receipt with the executor's stronger facts; an id
the host never recorded, for a task no longer running or one whose replies a restore may have
lost, is looked up at the executor, whose receipt is imported as evidence. Only an id neither
holds meets the closure rules (the task running and not activating, its question known and
unanswered, thread C's attestation on a thread-bound engagement); it is accepted in one
transaction with its event, its question answered and its ``deliver_reply`` recorded, and the
command is sent once before the answer. The forwarder (:meth:`SessionAuthority.forward_replies`)
learns a lost answer by the command's id and sends the same command again only to the executor
epoch it was recorded under; otherwise the reply's outcome is unknown. A task may name the
settled task it follows up (``follow_up_of``).

R2's credential guard (R2 section 6.7; :class:`CredentialGuard`): every prompt, every proposal's
brief and purpose, every reply and your own briefs are checked for a credential the host holds
(the live coordinator credential, the executor, launcher and relay keys, the exec and exec control
tokens of the dispatch holding the slot) before anything is persisted. The answer is judged once,
before the relay is asked and only for an id not yet held, and a refusal
(``payload_contains_credential``) is raised right after the known-id checks. A refused task or
proposal leaves a content-free receipt for 24 hours, written once the intake's transaction rolled
back and served by the task's or the request's read while no record holds the id. K11 (R2 section
13): a delegation refused or closed ``stale_selection`` leaves its brief's digest for 24 hours,
and a task later taken in with that brief is marked in the timeline
(``redelegated_after_selection_change``): detection only.

R3 (sections 5.4, 6.2 and 6.4): the engagement's execution mode and the launcher's terminals.
In interactive mode a delegation needs its Claude Code terminal live and ready with Codex as
its writer, and nothing falls back to headless: a delegation is refused at intake, and a task
waiting for its dispatch is closed, ``terminal_unavailable`` while no process runs,
``human_in_control`` while you hold the writer role, and ``terminal_not_ready`` otherwise, as
no delegated turn is delivered to the terminal. A selection or session change you decide waits
for headless mode, refused with the same codes before anything is recorded. The launcher's
terminal records reach the authority page by page (:meth:`SessionAuthority.terminal_page`):
each page's turn entries are applied to the host's turns in one transaction, and at each seed
of that view a turn the host holds as not ended whose terminal is not the live one is settled
``unknown`` (``process_ended``). The executor dispatch of each terminal whose run ended is
closed (``close_process``), and after each seed so is every process dispatch the executor lists
that is neither the live terminal's nor opened by the host in the last two minutes
(:meth:`SessionAuthority.close_processes`).
"""

from __future__ import annotations

import json
import logging
import secrets
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, ClassVar, Self

from orbital_core.bridges.auth.message_authenticator import MessageAuthenticator
from orbital_core.bridges.auth.nonce_cache import NonceCache
from orbital_core.bridges.auth.shared_key import SharedKey
from orbital_core.bridges.models.attestation import (
    Attestation,
    AttestationState,
    AttestedContent,
)
from orbital_core.bridges.models.capabilities import Capabilities
from orbital_core.bridges.models.claude_session import ClaudeSession, SessionOrigin
from orbital_core.bridges.models.decision_context import (
    DecisionContext,
    HistoryHead,
    InstructionPiece,
    SkillEntry,
)
from orbital_core.bridges.models.decision_verdict import DecisionVerdict
from orbital_core.bridges.models.delivery_outcome import DeliveryOutcome
from orbital_core.bridges.models.dispatch_grant import DispatchGrant, LaunchMode
from orbital_core.bridges.models.dispatch_state import DispatchState
from orbital_core.bridges.models.engagement import Engagement, EngagementMode
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.error_detail import ErrorDetail
from orbital_core.bridges.models.event_class import EventClass
from orbital_core.bridges.models.event_kind import EventKind
from orbital_core.bridges.models.execution_mode import ExecutionMode
from orbital_core.bridges.models.executor_command import (
    CapacityReservation,
    DeliverReply,
    DeliveryRefusal,
    ExecutorCommand,
    ExecutorCommandKind,
    ExecutorReservation,
    ReservationRefusal,
    ReservationState,
)
from orbital_core.bridges.models.hold_kind import HoldKind
from orbital_core.bridges.models.launcher_command import (
    CommandReceipt,
    LauncherCommand,
    LauncherCommandKind,
    ReceiptState,
)
from orbital_core.bridges.models.operator_decision import (
    PRINCIPAL_PATTERN,
    DecisionOperation,
    DecisionSource,
    DecisionTarget,
    EngagementSpec,
    ExtensionSpec,
    FirstTask,
    OperatorDecision,
)
from orbital_core.bridges.models.outcome_class import OutcomeClass
from orbital_core.bridges.models.recovery_hold import RecoveryHold
from orbital_core.bridges.models.reply_receipt import (
    ExecutorReplyReceipt,
    ForwardingState,
    ReplyReceipt,
    ReplyRequest,
)
from orbital_core.bridges.models.request_kind import RequestKind
from orbital_core.bridges.models.request_state import RequestState
from orbital_core.bridges.models.selection_snapshot import (
    SelectionPointer,
    SelectionSnapshot,
    WorkingSummary,
    transition_marker,
)
from orbital_core.bridges.models.selection_transition import SelectionTransition
from orbital_core.bridges.models.session_request import SessionRequest
from orbital_core.bridges.models.session_state import SessionState
from orbital_core.bridges.models.skill_installation import (
    SkillAgent,
    SkillInstallation,
    SkillSubmission,
    WorkerSkillAnswer,
    check_absolute_path,
)
from orbital_core.bridges.models.task_event import PayloadTooLargeError
from orbital_core.bridges.models.task_record import (
    CodexSkill,
    DeadlineExtension,
    DeferralReason,
    EndpointEnforcement,
    EnforcementState,
    ExtensionOutcome,
    SkillCheck,
    TaskDeferral,
    TaskOrigin,
    TaskRecord,
    Termination,
    TerminationState,
)
from orbital_core.bridges.models.task_status import TaskStatus
from orbital_core.bridges.models.time_bound import BoundedInstant, to_unix_ns
from orbital_core.bridges.models.transition_event import TransitionClosure, TransitionEvent
from orbital_core.bridges.models.transition_kind import TransitionKind
from orbital_core.bridges.models.utils import (
    canonical_json,
    encode_text,
    format_time,
    is_task_id,
    is_uuid,
    new_id,
    new_task_id,
    optional_time,
    parse_time,
    sha256_hex,
    utc_now,
)
from orbital_core.bridges.models.worker_skill_mode import WorkerSkillMode, WorkerSkillScope
from orbital_core.bridges.models.working_state import REPORT_CAPACITY, WorkingState
from orbital_core.bridges.reports.utils import CredentialGuard, EventBounds
from orbital_core.bridges.utils import encode_base64
from orbital_core.host.authority_store import (
    AttestationUse,
    AuthorityStore,
    CommandRow,
    CredentialRow,
    DecisionRow,
    DrainRow,
    ExtensionRow,
    IssuedDocument,
    RefusalReceiptRow,
    ReplyRow,
    ReservationRow,
    SelectionRow,
    StorageUnavailableError,
    TurnRow,
)
from orbital_core.host.authorization_epoch import AuthorizationEpoch
from orbital_core.host.codex_link import ATTESTATION_WAIT_SECONDS, CodexLink
from orbital_core.host.decision_verifier import (
    MAX_DOCUMENT_BYTES,
    AuthenticatedDecision,
    DecisionRefusedError,
    DecisionVerifier,
    Replay,
    VerifiedDecision,
    peek_decision_id,
)
from orbital_core.host.event_log import (
    EventCursorError,
    EventCursorExpiredError,
    EventLog,
    ReplyConflictError,
)
from orbital_core.host.executor_link import MAX_LISTED_PROCESSES, ExecutorLink, command_to_send
from orbital_core.host.host_config import (
    DEFAULT_DEFERRED_TASK_MAX_SECONDS,
    DEFAULT_EVENT_STORE_LIMIT,
)
from orbital_core.host.launcher_link import (
    LauncherLink,
    LauncherTerminal,
    LauncherTerminals,
    executor_report,
    grant_skill_fields,
    intake_worker_skill,
    worker_skill_labels,
)
from orbital_core.host.report_capacity import (
    GRANT_POLL_SECONDS,
    GRANT_RENEWED,
    STORE_READER_PINNED,
    TRANSITION_CLOSED,
    UNRESOLVED,
    CapacityLedger,
    CapacitySizes,
    GrantState,
    GrantStep,
    StoreMeter,
    grant_reservation,
)
from orbital_core.host.skill_registry import VIA_ENROLL, VIA_REGISTER, SkillRegistry
from orbital_core.host.transition_coordinator import (
    TransitionCoordinator,
    check_resolution,
    is_waiting,
)
from orbital_core.host.turn_evidence import LIVE, TurnState, apply_turns
from orbital_core.host.utils import (
    COMMAND_BUDGET_SECONDS,
    DISPATCH_POLL_SECONDS,
    REQUEST_LIFETIME,
    TOKEN_BYTES,
    AuthorityError,
    DispatchRun,
    HeldError,
    LinkError,
    LiveTokens,
    StoppingError,
    new_credential,
    token_digest,
)
from orbital_core.terminals.writer_state import WriterOwner

LOG = logging.getLogger("orbital.host.authority")

# R1's default maximum execution timeout (ORBITAL_BRIDGE_MAX_EXECUTION_TIMEOUT), kept by the host.
MAX_EXECUTION_TIMEOUT_SECONDS = 14400
MAX_BRIEF_BYTES = 1024 * 1024
# R2 section 6.7 (D14) and section 13 (K11): how long a refusal receipt is kept; the answers to a
# submission carrying a credential the host holds, with and without a receipt.
RECEIPT_KEEP = timedelta(hours=24)
CREDENTIAL_REFUSED = "The request carries a credential ORBITAL holds; nothing was kept."
CREDENTIAL_REFUSED_KEPT = (
    "The request carries a credential ORBITAL holds; nothing was kept but a refusal receipt."
)
DEFAULT_CUTOFF = timedelta(minutes=30)
DEFAULT_APPROVAL = timedelta(minutes=30)
DEFAULT_PURPOSE = "selected by the operator"
MAX_LIST = 500
# The launcher's problems an enrolment refusal shows (the first ones).
MAX_SHOWN_PROBLEMS = 5
DELEGATE = "delegate"
# R2's reply (section 6.3): the attested operation, and the kind its attestation is bound to.
REPLY = "reply"
# Codex's requests (section 7.5): the attested command of each kind, and the operation of the
# decision answering it.
PROPOSE_OPERATIONS = {
    RequestKind.CREATE_AND_SELECT: "propose create",
    RequestKind.SWITCH: "propose switch",
}
WITHDRAW_OPERATION = "propose withdraw"
REQUEST_OPERATIONS = {
    RequestKind.CREATE_AND_SELECT: DecisionOperation.CREATE_AND_SELECT,
    RequestKind.SWITCH: DecisionOperation.SWITCH,
}
# The attested form reads the brief from its here-document: the one positional argument is "-".
ATTESTED_ARGUMENTS = ("-",)
# The relay's answers to a consumption report that a retry cannot change (404, 409).
FINAL_REPORT_REFUSALS = frozenset({404, 409})
# A prompt's first line the pinned CLI would interpret locally, refused at admission
# (input_reserved_prefix; section 8.2 step 3). The launcher's release check applies the same
# rule; Phase F's F-1 lists any other prefix.
RESERVED_PREFIXES = ("/",)
# How long the dispatcher waits for a link at the commitment (section 8.1 step 3).
LINK_WAIT_SECONDS = 5.0
WAITING_STATES = frozenset({DispatchState.ACCEPTED, DispatchState.DEFERRED})
# An extension applies to a task whose process the launcher started (section 6.6).
EXTENSION_RUNNING = frozenset({DispatchState.LAUNCHED, DispatchState.RUNNING})
# The launcher's record of an extension, once final: its one outcome (D30).
EXTENSION_FINAL = {
    "applied": ExtensionOutcome.APPLIED,
    "refused": ExtensionOutcome.REFUSED,
    "not_propagated": ExtensionOutcome.NOT_PROPAGATED,
}
# The host's relay of a prepare is a copy (the launcher's own exchange decides): tried this long.
PREPARE_RELAY_SECONDS = 5.0
# The launcher's deadline action, by its cause; the exec service's freeze at a deadline.
LAUNCHER_DEADLINE_CAUSES = frozenset({"deadline", "time_basis_stepped", "time_bound_lost"})
WORKER_DEADLINE_CAUSES = frozenset({"deadline", "launcher_freeze", "time_bound_lost"})
RECORD_PAGE = 500
RECORD_PAGES = 40
# What an independent instrument can report (section 6.6's two failures kept apart).
BREACH_EFFECTS = frozenset({"write", "submission"})
INSTRUMENT_EFFECTS = BREACH_EFFECTS | {"response"}
# The launcher's records that end a dispatch's process, its launch, or (at a launcher's
# restart) the dispatch a previous incarnation ran.
ENDED_RECORDS = frozenset({"process_ended", "launch_failed", "dispatch_lost"})
# The launcher's records noted on the task as they are (sections 5.7 and D31).
NOTED_RECORDS = frozenset({"cwd_outside_tree", "quarantined", "quarantine_failed"})
# The causes of the launcher's ``work_closed`` that mean the deadline was reached (R2 section
# 6.1): a stepped time basis is recorded as the cause of a late freeze. A lost time bound is
# not one.
DEADLINE_REACHED_CAUSES = frozenset({"deadline", "time_basis_stepped"})
# A transition closed with one of these closures is an activation that failed (section 7.6).
FAILED_CLOSURES = frozenset(
    {
        TransitionClosure.FAILED,
        TransitionClosure.SESSION_UNAVAILABLE,
        TransitionClosure.HISTORY_MISMATCH,
        TransitionClosure.RELEASE_GATE_UNQUALIFIED,
        TransitionClosure.UNKNOWN,
    }
)
# R3 (section 5.4): what an interactive-mode refusal says, by its code.
INTERACTIVE_REASONS = {
    ErrorCode.TERMINAL_UNAVAILABLE: "its Claude Code terminal is not running",
    ErrorCode.HUMAN_IN_CONTROL: "you hold its Claude Code terminal's writer role",
    ErrorCode.TERMINAL_NOT_READY: "its Claude Code terminal is not ready for a delegated turn",
}
# R3 (section 6.4): the states of a turn that has not ended, as the store reads them, and why
# the host settles such a turn at a seed of the launcher's terminals: its terminal is not the
# live one, so its process has ended.
LIVE_TURN_STATES = tuple(sorted(state.value for state in LIVE))
TURN_PROCESS_ENDED = "process_ended"
# R3 (section 6.2): a process dispatch the host opened this recently is not closed for missing
# from the launcher's terminals, whose record of its start may not be read yet.
PROCESS_GRACE = timedelta(minutes=2)


class CoordinatorKey(MessageAuthenticator):
    """The agent gateway's key: the open engagement's live coordinator credential.

    It remembers which credential it is, so a request authenticated just before a rotation is
    still known to carry the old generation when it reaches the lock.
    """

    def __init__(
        self, credential: CredentialRow, *, clock_skew_seconds: int, nonce_cache: NonceCache
    ) -> None:
        super().__init__(
            SharedKey.from_text(credential.secret),
            clock_skew_seconds=clock_skew_seconds,
            nonce_cache=nonce_cache,
        )
        self.engagement_id = credential.engagement_id
        self.credential_id = credential.credential_id
        self.generation = credential.generation


@dataclass(frozen=True, slots=True)
class TaskSubmission:
    """A task submission: ``POST /v2/tasks`` (required keys strict, unknown keys ignored, D14), or
    an R1 ``POST /v1/tasks`` (``api`` 1, nothing but the three R1 fields).

    ``attested`` is the content of the command thread C's model emitted, as the CLI rebuilds it
    from its own argv and input (section 7.5); the host computes its digest and compares it with
    the relay's attestation.

    R2 adds four optional fields (R2 section 7.1): ``codex_skill``, the coordinator skill the
    delegation names (``{"revision", "install_id"}``, checked by the host and never refusing);
    ``worker_reports`` (default ``true``); ``worker_skill``, ``loaded`` (the default) or
    ``quoted``; and ``follow_up_of``, the settled task of the same engagement this one follows
    up (R2 section 6.3).
    """

    task_id: str
    prompt: str
    execution_timeout_seconds: int
    engagement_id: str | None = None
    thread_hint: str | None = None
    expected_session_id: str | None = None
    expected_selection_revision: int | None = None
    attested: AttestedContent | None = None
    api: int = 2
    codex_skill: CodexSkill | None = None
    worker_reports: bool = True
    worker_skill: WorkerSkillMode = WorkerSkillMode.LOADED
    follow_up_of: str | None = None

    REQUIRED: ClassVar[tuple[str, ...]] = ("task_id", "prompt", "execution_timeout_seconds")

    def __post_init__(self) -> None:
        if not is_task_id(self.task_id):
            raise ValueError("task_id must be a canonical, lowercase UUID version 4")
        if not isinstance(self.prompt, str) or not self.prompt.strip():
            raise ValueError("prompt must be a non-blank string")
        encode_text(self.prompt)
        _check_timeout(self.execution_timeout_seconds)
        for name in ("engagement_id", "thread_hint", "expected_session_id"):
            value = getattr(self, name)
            if value is not None and not is_uuid(value):
                raise ValueError(f"{name} must be a canonical UUID or null")
        revision = self.expected_selection_revision
        if revision is not None and (
            isinstance(revision, bool) or not isinstance(revision, int) or revision < 0
        ):
            raise ValueError("expected_selection_revision must be an integer of at least 0")
        if (self.expected_session_id is None) != (revision is None):
            raise ValueError(
                "expected_session_id and expected_selection_revision are given together"
            )
        if self.attested is not None and not isinstance(self.attested, AttestedContent):
            raise ValueError("attested must be the attested content or null")
        if self.api not in (1, 2):
            raise ValueError("api is 1 or 2")
        if self.codex_skill is not None and (
            not isinstance(self.codex_skill, CodexSkill) or self.codex_skill.check is not None
        ):
            raise ValueError("codex_skill names a revision and an install id")
        if not isinstance(self.worker_reports, bool):
            raise ValueError("worker_reports must be a boolean")
        if self.worker_skill not in (WorkerSkillMode.LOADED, WorkerSkillMode.QUOTED):
            raise ValueError('worker_skill is "loaded" or "quoted"')
        if self.follow_up_of is not None and not is_task_id(self.follow_up_of):
            raise ValueError("follow_up_of must be a task id or null")

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse a ``/v2/tasks`` body; raise ``ValueError`` if it is invalid."""
        if not isinstance(value, Mapping):
            raise ValueError("the request body must be a JSON object")
        missing = [key for key in cls.REQUIRED if key not in value]
        if missing:
            raise ValueError(f"the request is missing {', '.join(missing)}")
        attested = value.get("attested")
        codex = value.get("codex_skill")
        if codex is not None and not isinstance(codex, Mapping):
            raise ValueError("codex_skill must be an object or null")
        reports = value.get("worker_reports")
        mode = value.get("worker_skill")
        if mode is not None and mode not in (WorkerSkillMode.LOADED, WorkerSkillMode.QUOTED):
            raise ValueError('worker_skill is "loaded" or "quoted"')
        return cls(
            codex_skill=None
            if codex is None
            else CodexSkill(_text(codex, "revision"), _text(codex, "install_id")),
            worker_reports=True if reports is None else reports,
            worker_skill=WorkerSkillMode.LOADED if mode is None else WorkerSkillMode(mode),
            task_id=_text(value, "task_id"),
            prompt=_text(value, "prompt"),
            execution_timeout_seconds=_integer(value, "execution_timeout_seconds"),
            engagement_id=_optional_text(value, "engagement_id"),
            thread_hint=_optional_text(value, "thread_hint"),
            expected_session_id=_optional_text(value, "expected_session_id"),
            expected_selection_revision=_optional_integer(value, "expected_selection_revision"),
            attested=None if attested is None else AttestedContent.from_dict(attested),
            follow_up_of=_optional_text(value, "follow_up_of"),
        )

    @property
    def prompt_sha256(self) -> str:
        """SHA-256 of the prompt's UTF-8 bytes (the attested body's digest)."""
        return sha256_hex(encode_text(self.prompt))

    def payload_sha256(self) -> str:
        """What an identical resubmission must match; the attestation is not part of it, so a
        resubmission without one returns the record (section 8.1, step 1.3). R2's options join
        it only where they differ from their defaults, so a submission without them keeps R1a's
        digest, and an id reused with another option is ``task_id_conflict`` (IT-2-15)."""
        document: dict[str, Any] = {
            "api": self.api,
            "task_id": self.task_id,
            "prompt_sha256": self.prompt_sha256,
            "execution_timeout_seconds": self.execution_timeout_seconds,
            "expected_session_id": self.expected_session_id,
            "expected_selection_revision": self.expected_selection_revision,
        }
        if self.codex_skill is not None:
            document["codex_skill"] = {
                "revision": self.codex_skill.revision,
                "install_id": self.codex_skill.install_id,
            }
        if not self.worker_reports:
            document["worker_reports"] = False
        if self.worker_skill is not WorkerSkillMode.LOADED:
            document["worker_skill"] = self.worker_skill.value
        if self.follow_up_of is not None:
            document["follow_up_of"] = self.follow_up_of
        return sha256_hex(canonical_json(document))


@dataclass(frozen=True, slots=True)
class RequestSubmission:
    """A request: ``POST /v2/session-requests`` (required keys strict, unknown keys ignored,
    D14).

    ``attested`` is the ``propose create`` or ``propose switch`` command thread C's model
    emitted, as the CLI rebuilds it from its own argv and input (section 7.5). On a thread-bound
    engagement the command names the selection it starts from: ``--session S --revision N``, or
    ``--revision 0`` alone while no session is selected (revision 0 is only ever the unbound
    selection).
    """

    kind: RequestKind
    request_id: str
    purpose: str
    brief: str
    execution_timeout_seconds: int
    target_session_id: str | None = None
    engagement_id: str | None = None
    thread_hint: str | None = None
    expected_session_id: str | None = None
    expected_selection_revision: int | None = None
    attested: AttestedContent | None = None

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "kind",
        "request_id",
        "purpose",
        "brief",
        "execution_timeout_seconds",
    )

    def __post_init__(self) -> None:
        if not isinstance(self.kind, RequestKind):
            raise ValueError("kind must be create_and_select or switch")
        if not is_task_id(self.request_id):
            raise ValueError("request_id must be a canonical, lowercase UUID version 4")
        for name in ("purpose", "brief"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-blank string")
            encode_text(value)
        _check_timeout(self.execution_timeout_seconds)
        if self.kind is RequestKind.SWITCH:
            if not is_uuid(self.target_session_id):
                raise ValueError("a switch names its target session (target_session_id)")
        elif self.target_session_id is not None:
            raise ValueError("a create names no target session")
        for name in ("engagement_id", "thread_hint", "expected_session_id"):
            value = getattr(self, name)
            if value is not None and not is_uuid(value):
                raise ValueError(f"{name} must be a canonical UUID or null")
        revision = self.expected_selection_revision
        if revision is None:
            if self.expected_session_id is not None:
                raise ValueError("expected_session_id comes with expected_selection_revision")
        elif isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
            raise ValueError("expected_selection_revision must be an integer of at least 0")
        elif (self.expected_session_id is None) != (revision == 0):
            raise ValueError(
                "expected_session_id names the selected session; only revision 0 has none"
            )
        if self.attested is not None and not isinstance(self.attested, AttestedContent):
            raise ValueError("attested must be the attested content or null")

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse a ``/v2/session-requests`` body; raise ``ValueError`` if it is invalid."""
        if not isinstance(value, Mapping):
            raise ValueError("the request body must be a JSON object")
        missing = [key for key in cls.REQUIRED if key not in value]
        if missing:
            raise ValueError(f"the request is missing {', '.join(missing)}")
        try:
            kind = RequestKind(_text(value, "kind"))
        except ValueError:
            raise ValueError("kind must be create_and_select or switch") from None
        attested = value.get("attested")
        return cls(
            kind=kind,
            request_id=_text(value, "request_id"),
            purpose=_text(value, "purpose"),
            brief=_text(value, "brief"),
            execution_timeout_seconds=_integer(value, "execution_timeout_seconds"),
            target_session_id=_optional_text(value, "target_session_id"),
            engagement_id=_optional_text(value, "engagement_id"),
            thread_hint=_optional_text(value, "thread_hint"),
            expected_session_id=_optional_text(value, "expected_session_id"),
            expected_selection_revision=_optional_integer(value, "expected_selection_revision"),
            attested=None if attested is None else AttestedContent.from_dict(attested),
        )

    @property
    def brief_sha256(self) -> str:
        """SHA-256 of the brief's UTF-8 bytes (the attested body's digest)."""
        return sha256_hex(encode_text(self.brief))

    def payload_sha256(self) -> str:
        """What an identical resubmission must match, stored as the request's
        ``content_digest``; the attestation is not part of it (section 8.1, step 1.3)."""
        return sha256_hex(
            canonical_json(
                {
                    "kind": self.kind.value,
                    "request_id": self.request_id,
                    "purpose": self.purpose,
                    "target_session_id": self.target_session_id,
                    "brief_sha256": self.brief_sha256,
                    "execution_timeout_seconds": self.execution_timeout_seconds,
                    "expected_session_id": self.expected_session_id,
                    "expected_selection_revision": self.expected_selection_revision,
                }
            )
        )


@dataclass(frozen=True, slots=True)
class RequestWithdrawal:
    """``POST /v2/session-requests/<id>/withdraw``: on a thread-bound engagement it carries the
    attested ``propose withdraw ID`` command line (section 7.5's line form)."""

    request_id: str
    engagement_id: str | None = None
    thread_hint: str | None = None
    attested: AttestedContent | None = None

    def __post_init__(self) -> None:
        if not is_task_id(self.request_id):
            raise ValueError("the request id must be a canonical, lowercase UUID version 4")
        for name in ("engagement_id", "thread_hint"):
            value = getattr(self, name)
            if value is not None and not is_uuid(value):
                raise ValueError(f"{name} must be a canonical UUID or null")
        if self.attested is not None and not isinstance(self.attested, AttestedContent):
            raise ValueError("attested must be the attested content or null")

    @classmethod
    def from_dict(cls, request_id: str, value: object) -> Self:
        """Parse a withdrawal's body; raise ``ValueError`` if it is invalid."""
        if not isinstance(value, Mapping):
            raise ValueError("the request body must be a JSON object")
        attested = value.get("attested")
        return cls(
            request_id=request_id,
            engagement_id=_optional_text(value, "engagement_id"),
            thread_hint=_optional_text(value, "thread_hint"),
            attested=None if attested is None else AttestedContent.from_dict(attested),
        )


@dataclass(frozen=True, slots=True)
class _Fetched:
    """The relay's answer for one attested command, obtained before the lock."""

    attestation: Attestation | None
    reachable: bool


@dataclass(frozen=True, slots=True)
class _Applied:
    """What applying a decision returns: the answer, the answer stored for a replay (never a
    secret), the decision's recorded state and whether the gateway key changed."""

    shown: dict[str, Any]
    stored: dict[str, Any]
    state: str
    key_changed: bool = False


@dataclass(frozen=True, slots=True)
class _ReplyPrior:
    """What judging a reply needs from the executor and the relay, asked for before the lock,
    and the state it was asked for: whether the task was found and the host held the reply id;
    whether the executor was asked for its receipt, could be, and what it holds; and, for an
    id the host did not hold on a running task, the relay's attestation of the command; R2
    (section 6.7): for such an id, whether its body carries a credential the host holds, judged
    before the relay is asked (``None``: not judged)."""

    found_task: bool = False
    known: bool = False
    asked: bool = False
    reachable: bool = False
    receipt: ExecutorReplyReceipt | None = None
    fetched: _Fetched | None = None
    carries: bool | None = None


@dataclass(frozen=True, slots=True)
class _ReplyOutcome:
    """A reply's answer, its status and document; the ``deliver_reply`` to send once the
    acceptance has committed; and whether an attestation was consumed."""

    status: int
    document: dict[str, Any]
    command: ExecutorCommand | None = None
    attested: bool = False


class SessionAuthority(TransitionCoordinator):
    """The host's authority: one lock over the store's engagements, selections and tasks."""

    def __init__(
        self,
        store: AuthorityStore,
        epoch: AuthorizationEpoch,
        verifier: DecisionVerifier,
        *,
        launcher: LauncherLink,
        executor: ExecutorLink,
        relay: CodexLink,
        clock_skew_seconds: int = 300,
        retained_tasks: int = 100,
        capacity: CapacitySizes | None = None,
        deferred_task_max_seconds: int = DEFAULT_DEFERRED_TASK_MAX_SECONDS,
        meter: StoreMeter | None = None,
        key_texts: Sequence[str] = (),
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        if retained_tasks < 1:
            raise ValueError("retained_tasks must be at least 1")
        if deferred_task_max_seconds < 1:
            raise ValueError("deferred_task_max_seconds must be at least 1")
        self._store = store
        self._retained = retained_tasks
        self._epoch = epoch
        self._verifier = verifier
        self._launcher = launcher
        self._executor = executor
        self._relay = relay
        self._skew = clock_skew_seconds
        self._now = now
        self._lock = threading.RLock()
        # R2 section 6.6: the executor epoch under which the executor grants the host had not
        # settled were last reconciled by their ids (none since this start); nothing is
        # dispatched under another while any is unsettled. One reconciliation or cancellation
        # pass runs at a time (``_grants_lock``, never taken under ``_lock``).
        self._grants_epoch: str | None = None
        self._grants_lock = threading.Lock()
        self._nonces = NonceCache(ttl_seconds=2 * clock_skew_seconds)
        self._key: CoordinatorKey | None = None
        self._listeners: list[Callable[[MessageAuthenticator | None], None]] = []
        # The slot: the task whose dispatch holds it, from its commitment until its termination
        # is verified. It is held in memory: at a start, the reconciliation gives it back to the
        # dispatch an earlier epoch left holding it (section 8.6).
        self._slot: str | None = None
        self._dispatch_lock = threading.Lock()
        self._dispatchers: dict[str, threading.Thread] = {}
        self._closing = threading.Event()
        # The capacity step's hook (section 8.1 step 2), empty: R2 takes the host's reservation
        # and the executor's grant in the commitment's wait instead; fixtures hold it.
        self.capacity_step: Callable[[TaskRecord], None] = _no_capacity
        # Called with X right before 2a's transaction, no lock held; fixtures hold it.
        self.before_authority: Callable[[SelectionTransition], None] = _no_authority_hook
        # R2 (section 8.1): the skill registrations; the launcher is asked about the worker
        # skill by one caller at a time, without the authority's lock.
        self._skills = SkillRegistry(store)
        self._skill_lock = threading.Lock()
        # R2 (section 6.6, D18): the capacity ledger, whose reservations admit or defer each
        # task; a task deferred longer than the maximum since its intake closes unstarted.
        self._capacity = CapacityLedger(
            store,
            capacity or CapacitySizes.of(DEFAULT_EVENT_STORE_LIMIT, EventBounds()),
        )
        self._deferred_max = deferred_task_max_seconds
        # R2 (section 6.6, D20): the store as measured, which defers admission while its files
        # are above the physical limit or its volume below the free-space floor; without a
        # meter (the in-process stacks), the store always admits and the floor is never reached.
        self._meter = meter
        # R2 (sections 6.1 and 6.2): the task events. The log observes every task the store
        # writes from here on and appends its lifecycle events in the same transaction, and
        # releases a task's reservation in the one that makes its stream final. Below the
        # floor it writes no progress or late event and reclaims nothing by compaction.
        self._events = EventLog(
            store,
            host_instance_id=epoch.host_instance_id,
            clock=now,
            capacity=self._capacity,
            floor=self._at_floor,
        )
        self._events.install()
        # R2 (section 6.3): the submissions in flight, counted by reply id (two of one reply may
        # overlap); while one is, the reply's first send may be too, and the forwarder leaves
        # the reply alone.
        self._sending: dict[str, int] = {}
        self._sending_lock = threading.Lock()
        # R2 (section 6.7): the component keys' texts (each as its file holds it and in its
        # bytes' own form, ``credential_texts``), and the token digests of the dispatch the
        # host carried last, which the credential guard checks submissions for. A text too
        # short to be a key is refused here (``ValueError``).
        self._key_texts = tuple(key_texts)
        CredentialGuard(texts=self._key_texts)
        self._live_tokens = LiveTokens()
        # R3 (sections 6.2 and 6.4): the launcher's terminals as this authority last accepted
        # them (:meth:`terminal_page`; ``None`` before the follower's first seed); the executor
        # dispatches to close, in the order noted; how many listings of the executor's
        # processes the seeds asked for, and how many were done (:meth:`close_processes`). One
        # pass of the sweep runs at a time (``_process_lock``, never taken under ``_lock``).
        self._terminals: LauncherTerminals | None = None
        self._to_close: dict[str, None] = {}
        self._listings_wanted = 0
        self._listings_done = 0
        self._process_lock = threading.Lock()
        self._reload_key()

    @property
    def epoch(self) -> AuthorizationEpoch:
        return self._epoch

    @property
    def retained_tasks(self) -> int:
        """How many finished tasks keep their response text (D15)."""
        return self._retained

    @property
    def store(self) -> AuthorityStore:
        return self._store

    @property
    def capacity(self) -> CapacityLedger:
        """The capacity ledger (R2 section 6.6)."""
        return self._capacity

    @property
    def events(self) -> EventLog:
        """The task events (R2 section 6.1), which the host service's upkeep judges."""
        return self._events

    # --- the coordinator credential ------------------------------------------------------

    def coordinator_key(self) -> CoordinatorKey | None:
        """The agent gateway's current key; ``None`` while no engagement is open."""
        return self._key

    def on_key_change(self, listener: Callable[[MessageAuthenticator | None], None]) -> None:
        """Call *listener* with the gateway's key now and whenever it changes."""
        self._listeners.append(listener)
        listener(self._key)

    def _reload_key(self) -> None:
        with self._lock:
            engagement = self._store.open_engagement()
            credential = (
                None
                if engagement is None
                else self._store.live_credential(engagement.engagement_id)
            )
            self._key = (
                None
                if credential is None
                else CoordinatorKey(
                    credential, clock_skew_seconds=self._skew, nonce_cache=self._nonces
                )
            )
            for listener in self._listeners:
                listener(self._key)

    # --- the credential guard and refusal receipts (R2 section 6.7, D14; section 13, K11) --

    def _credential_guard(self) -> CredentialGuard:
        """The credentials the host holds (R2 section 6.7): the live coordinator credential's
        text, the executor, launcher and relay keys' texts (as their files hold them and in
        their bytes' own form), and the exec and exec control tokens of the dispatch holding
        the slot, by digest. Built for each check and read without the lock: a credential
        issued meanwhile cannot be in a text written before it."""
        return CredentialGuard(
            texts=(*self._key_texts, *self._store.live_secrets()),
            digests=self._live_tokens.digests(self._slot),
        )

    def _carries_credential(self, *texts: str) -> bool:
        """Whether any of *texts* carries a credential the host holds: yes or no only, never
        which or where."""
        guard = self._credential_guard()
        return any(guard.found_in(text) for text in texts)

    def _credential_refusal(
        self, what: str, message: str, *, task_id: str | None = None
    ) -> AuthorityError:
        """The refusal of a submission carrying a credential the host holds, logged by what it
        was and its id: never the payload or the credential."""
        LOG.info("%s refused: %s", what, ErrorCode.PAYLOAD_CONTAINS_CREDENTIAL.value)
        return AuthorityError(ErrorCode.PAYLOAD_CONTAINS_CREDENTIAL, message, task_id=task_id)

    def _keep_refusal(
        self, task_id: str, source: str, digest: str, code: ErrorCode, now: datetime
    ) -> None:
        """Keep a refusal receipt (R2 section 6.7, D14; section 13, K11), the one record a
        refused submission leaves: written once the current transaction has rolled back, in a
        transaction of its own, under the store's lock and the authority's, which the intake
        holds. A receipt the store cannot write is only logged: the refusal stands."""
        receipt = RefusalReceiptRow(task_id, source, digest, code.value, now)
        store = self._store

        def keep() -> None:
            with store.transaction():
                store.put_refusal_receipt(receipt, expired_before=now - RECEIPT_KEEP)

        store.after_rollback(keep)

    def _served_receipt(self, receipt_id: str, source: str) -> RefusalReceiptRow | None:
        """The receipt a read serves for an id no record holds (R2 section 6.7, D14): a
        ``payload_contains_credential`` one of *source* (``task`` or ``request``), refused less
        than 24 hours ago. K11's rows are never served."""
        row = self._store.refusal_receipt(receipt_id)
        if (
            row is None
            or row.source != source
            or row.code != ErrorCode.PAYLOAD_CONTAINS_CREDENTIAL.value
            or row.refused_at <= self._now() - RECEIPT_KEEP
        ):
            return None
        return row

    def _mark_redelegation(self, record: TaskRecord, now: datetime) -> None:
        """R2 section 13 (K11), detection only: a task taken in with the brief of a delegation
        refused or closed ``stale_selection`` in the last 24 hours is marked in the timeline,
        your view ("re-delegated after a selection change"), naming the latest such delegation;
        nothing else changes."""
        refused = self._store.refusals_of(
            ErrorCode.STALE_SELECTION.value, record.prompt_sha256, now - RECEIPT_KEEP
        )
        if not refused:
            return
        self._store.record(
            "redelegated_after_selection_change",
            now,
            epoch=self._epoch.value,
            subject=record.task_id,
            detail={
                "refused_task_id": refused[0].task_id,
                "refused_at": format_time(refused[0].refused_at),
                "claude_session_id": record.claude_session_id,
                "selection_revision": record.selection_revision,
            },
        )

    # --- reads ---------------------------------------------------------------------------

    def capabilities(self) -> dict[str, Any]:
        """``GET /v2/capabilities``."""
        return Capabilities.current(self._epoch.host_instance_id, self._epoch.started_at).to_dict()

    def snapshot(self) -> SelectionSnapshot:
        """``GET /v2/selection``: one consistent view of the engagement and its selection."""
        with self._lock:
            now = self._now()
            self._refresh_requests(now)
            engagement = self._store.open_engagement()
            if engagement is None:
                holds = [hold for hold in self._store.open_holds() if hold.engagement_id is None]
                working = (
                    WorkingSummary(
                        WorkingState.HELD, holds[0].opened_at, reason=holds[0].kind.value
                    )
                    if holds
                    else WorkingSummary(WorkingState.UNBOUND, self._epoch.started_at)
                )
                return SelectionSnapshot(
                    host_instance_id=self._epoch.host_instance_id,
                    as_of=now,
                    authorization_epoch=self._epoch.value,
                    working=working,
                    holds=tuple(hold.to_dict() for hold in holds),
                    executor=self._executor_summary(),
                    enforcement=self._enforcement_summary(),
                )
            eid = engagement.engagement_id
            selection = self._store.current_selection(eid)
            transition = self._store.open_transition(eid)
            request = self._store.open_request(eid)
            last = self._store.last_closed_transition(eid)
            return SelectionSnapshot(
                host_instance_id=self._epoch.host_instance_id,
                as_of=now,
                authorization_epoch=self._epoch.value,
                working=self._working(engagement, selection),
                engagement=engagement.summary(),
                selection=None
                if selection is None
                else SelectionPointer(
                    selection.session_id, selection.revision, selection.committed_at
                ),
                pending_request=None if request is None else request.summary(),
                holds=tuple(hold.to_dict() for hold in self._open_holds(eid)),
                last_transition=None if last is None else _transition_summary(last),
                transition=None
                if transition is None
                else transition_marker(
                    transition.transition_id, transition.event.value, transition.updated_at
                ),
                last_activation_failure=_activation_failure(last),
                executor=self._executor_summary(),
                enforcement=self._enforcement_summary(),
            )

    def sessions_document(self) -> dict[str, Any]:
        """``GET /v2/sessions``: the engagement's sessions and which one is selected."""
        with self._lock:
            engagement = self._store.open_engagement()
            if engagement is None:
                return {"engagement_id": None, "selection": None, "sessions": []}
            eid = engagement.engagement_id
            selection = self._store.current_selection(eid)
            return {
                "engagement_id": eid,
                "selection": None
                if selection is None
                else {"claude_session_id": selection.session_id, "revision": selection.revision},
                "sessions": [session.to_dict() for session in self._store.sessions(eid)],
            }

    def transitions_document(self, after: int, limit: int) -> dict[str, Any]:
        """``GET /v2/transitions?after=&limit=``: the committed selection history (R1a-07)."""
        with self._lock:
            engagement = self._store.open_engagement()
            if engagement is None:
                return {"engagement_id": None, "transitions": [], "next_after": None}
            rows = self._store.selections(engagement.engagement_id, after, min(limit, MAX_LIST))
            entries = [self._history_entry(row) for row in rows]
            return {
                "engagement_id": engagement.engagement_id,
                "transitions": entries,
                "next_after": rows[-1].revision if rows else None,
            }

    def task(self, task_id: str) -> TaskRecord:
        """A task's stamped record, or ``unknown_task``."""
        record = self._store.task(task_id)
        if record is None:
            raise AuthorityError(
                ErrorCode.UNKNOWN_TASK, f"No task with id {task_id} is known.", task_id=task_id
            )
        return record

    def task_read(self, task_id: str) -> TaskRecord:
        """A task as a v2 read shows it (R2 sections 6.2 and 6.5): its stamped record with its
        events summary, the executor's refusal count, the worker's claims (``null`` for a task
        never dispatched) and the discrepancy between a ``met`` claim and a failed or timed-out
        outcome, read together, computed then and never stored; or ``unknown_task``."""
        with self._store.reading():
            return self._events.with_events(self.task(task_id))

    def task_document(self, task_id: str) -> dict[str, Any]:
        """``GET /v2/tasks/<id>`` (R2 section 7.1): the task as :meth:`task_read` shows it,
        with ``host_instance_id`` beside the record's keys, as on every read (a change tells
        the client the host service restarted); a client parses the record ignoring the keys
        it does not know (D14). R2 (section 6.7, D14): for an id no task holds, the refusal
        receipt kept for it answers instead, ``{"task_id", "refused", "at", "payload_sha256"}``,
        for 24 hours; a task always wins over a receipt."""
        try:
            record = self.task_read(task_id)
        except AuthorityError as exc:
            receipt = (
                self._served_receipt(task_id, "task")
                if exc.code is ErrorCode.UNKNOWN_TASK
                else None
            )
            if receipt is None:
                raise
            return {
                "task_id": task_id,
                "refused": receipt.code,
                "at": format_time(receipt.refused_at),
                "payload_sha256": receipt.payload_sha256,
            }
        return {**record.to_dict(), "host_instance_id": self._epoch.host_instance_id}

    def with_events(self, task: TaskRecord) -> TaskRecord:
        """*task* as :meth:`task_read` shows it, for a record just written (an intake's)."""
        return self._events.with_events(task)

    def events_document(
        self, task_id: str, *, after: int, limit: int, wait: float, coordinator: bool = False
    ) -> dict[str, Any]:
        """A page of a task's events (R2 section 7.1), waiting up to *wait* seconds for an
        actionable event, a full page or the settled task's reports, with no lock held while it
        waits (D20); ``unknown_task``, ``invalid_request`` for a cursor past the task's latest
        event, or ``cursor_expired`` for one below the events it retains (R2 section 6.6),
        naming ``earliest_retained_seq`` and ``host_instance_id``: the read resumes from
        ``earliest_retained_seq`` - 1. A read for the *coordinator* (the agent gateway's)
        records when each question on its page was first served to it (R2 section 6.3)."""
        try:
            page = self._events.read(task_id, after=after, limit=limit, wait=wait)
        except EventCursorError as exc:
            raise AuthorityError(ErrorCode.INVALID_REQUEST, str(exc), task_id=task_id) from None
        except EventCursorExpiredError as exc:
            raise AuthorityError(
                ErrorCode.CURSOR_EXPIRED,
                str(exc),
                task_id=task_id,
                detail={
                    "earliest_retained_seq": exc.earliest_retained_seq,
                    "host_instance_id": exc.host_instance_id,
                },
            ) from None
        if page is None:
            raise AuthorityError(
                ErrorCode.UNKNOWN_TASK, f"No task with id {task_id} is known.", task_id=task_id
            )
        if coordinator:
            self._events.note_served(page)
        return page.to_dict()

    def executor_document(self) -> dict[str, Any]:
        """The operator's view of the executor link (:meth:`link_document`) with one entry per
        task's reporting stream, the unfinished ones first, then the most recently finished
        (R2 section 7.1). R2 (sections 6.6 and 7.2): ``outbox``, the executor outbox's free
        capacity as its last answer stated it (``None`` until one did), and ``grants``, the
        executor grants the host has not settled, by state, with whether they are reconciled
        under the executor's current epoch (:meth:`reconcile_grants`). Reading records
        nothing."""
        reading = self._executor.outbox
        with self._lock:
            grants = self._grants_view()
        return {
            **self.link_document("executor"),
            "outbox": None if reading is None else reading.to_dict(),
            "grants": grants,
            "tasks": self._events.executor_tasks(),
        }

    def ingest_events(
        self, stream: EventClass, page: Mapping[str, Any], *, sent_ns: int, received_ns: int
    ) -> int:
        """One page of the executor's *stream* (R2 section 6.2), ingested under the authority's
        lock, which every task writer takes first, so a worker statement it records loses no
        concurrent write; returns the stream's cursor."""
        with self._lock:
            return self._events.ingest(stream, page, sent_ns=sent_ns, received_ns=received_ns)

    def holds_document(self) -> dict[str, Any]:
        return {"holds": [hold.to_dict() for hold in self._store.open_holds()]}

    def timeline_document(self, after: int, limit: int) -> dict[str, Any]:
        entries = self._store.timeline(after, min(limit, MAX_LIST))
        return {
            "entries": [entry.to_dict() for entry in entries],
            "next_after": entries[-1].seq if entries else None,
        }

    def transition_document(self, transition_id: str) -> dict[str, Any]:
        transition = self._store.transition(transition_id)
        if transition is None:
            raise AuthorityError(
                ErrorCode.TRANSITION_NOT_FOUND, f"No transition with id {transition_id} is known."
            )
        return {
            "transition": transition.to_dict(),
            "events": self._store.transition_events(transition_id),
            "drains": [_drain_view(row) for row in self._store.drains_of(transition_id)],
            "holds": [hold.to_dict() for hold in self._store.holds_of(transition_id)],
        }

    def requests_document(self, state: str | None, limit: int) -> dict[str, Any]:
        """``GET /v2/operator/requests?state=``: the requests, newest first, without briefs."""
        if state is not None:
            try:
                RequestState(state)
            except ValueError:
                raise AuthorityError(
                    ErrorCode.INVALID_REQUEST, f"{state!r} is not a request state."
                ) from None
        with self._lock:
            self._refresh_requests(self._now())
            requests = self._store.requests(state, min(limit, MAX_LIST))
        return {"requests": [request.summary() for request in requests]}

    def request_document(self, request_id: str) -> dict[str, Any]:
        """``GET /v2/operator/requests/<id>``: the request in full, its next input included,
        and your decision on it."""
        with self._lock:
            self._refresh_requests(self._now())
            request = self._store.request(request_id)
            if request is None:
                raise AuthorityError(
                    ErrorCode.REQUEST_NOT_FOUND, f"No request with id {request_id} is known."
                )
            return {"request": request.to_dict(), "decision": self._decision_summary(request)}

    def link_document(self, name: str) -> dict[str, Any]:
        """The operator's view of one component link: reachability, its hello, the host's
        record of the link and the commands still waiting for an answer."""
        link = {"launcher": self._launcher, "executor": self._executor, "relay": self._relay}[name]
        state = self._store.link_state(name)
        facts = link.facts
        return {
            "link": name,
            "reachable": link.up,
            "hello": None if facts is None else facts.document,
            "instance_id": state.instance_id,
            "epoch": state.epoch,
            "last_sequence_sent": state.last_sequence_sent,
            "last_record_sequence": state.last_record_sequence,
            "updated_at": format_time(state.updated_at),
            "unanswered_commands": [
                {
                    "command_id": row.command_id,
                    "sequence": row.sequence,
                    "kind": row.kind,
                    "recorded_at": format_time(row.recorded_at),
                }
                for row in self._store.unanswered_commands(name)
            ],
        }

    def launcher_record(
        self,
        *,
        after: int,
        limit: int,
        dispatch_id: str | None,
        transition_id: str | None,
        since: str | None,
    ) -> dict[str, Any]:
        """The launcher's record, read through the host: ids, digests, gate decisions,
        freezes, admissions and times; never text or credentials."""
        try:
            return self._launcher.state(
                after=after,
                limit=limit,
                dispatch_id=dispatch_id,
                transition_id=transition_id,
                since=since,
            )
        except LinkError as exc:
            raise AuthorityError(
                ErrorCode.LAUNCHER_UNREACHABLE, f"The launcher is unreachable: {exc}."
            ) from None

    def relay_attestations(self, thread: str | None = None) -> list[dict[str, Any]]:
        """The relay's ledger for *thread* (default: the bound thread), read through the
        host (never text)."""
        if thread is None:
            engagement = self._store.open_engagement()
            thread = None if engagement is None else engagement.codex_thread_id
        try:
            return self._relay.attestations(thread)
        except LinkError as exc:
            raise AuthorityError(
                ErrorCode.RELAY_UNREACHABLE, f"The relay is unreachable: {exc}."
            ) from None

    # --- task intake (section 8.1, step 1) -------------------------------------------------

    # --- skills (R2 sections 7.1, 7.2 and 8.1) -----------------------------------------------

    @property
    def skills(self) -> SkillRegistry:
        """The skill registrations."""
        return self._skills

    def skills_document(self, key: MessageAuthenticator | None) -> dict[str, Any]:
        """``GET /v2/skills/installations`` on the agent gateway: the open engagement's
        registrations, its worker skill's included, for its live coordinator credential."""
        coordinator = _require_coordinator(key)
        with self._lock:
            engagement = self._authorized_engagement(coordinator, None)
            return self._skills.listing(engagement.engagement_id, self._launcher_scope())

    def operator_skills_document(self) -> dict[str, Any]:
        """The same read on the operator socket (section 7.1): the open engagement's
        registrations, or none while no engagement is open."""
        with self._lock:
            engagement = self._store.open_engagement()
            eid = None if engagement is None else engagement.engagement_id
            return self._skills.listing(eid, self._launcher_scope())

    def register_skill(
        self, submission: SkillSubmission, key: MessageAuthenticator | None
    ) -> tuple[dict[str, Any], bool]:
        """``POST /v2/skills/installations``: register a Codex installation for the open
        engagement (section 7.1). It acts for no thread and changes no task, session or
        selection, so it takes the live coordinator credential and no attestation. Returns the
        answer and whether the registration is new (an identical one changes nothing)."""
        coordinator = _require_coordinator(key)
        with self._lock:
            engagement = self._authorized_engagement(coordinator, None)
            eid = engagement.engagement_id
            installation, created = self._skills.register_codex(
                eid, submission, self._now(), epoch=self._epoch.value
            )
        return {"engagement_id": eid, "installation": installation.to_dict()}, created

    def enroll_worker_skill(self, body: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
        """``POST /v2/operator/skills/enrollments`` ``{"path"}`` (``orbital-control skills
        enroll``, section 8.1): the launcher reads the installation at *path* in the launch
        sandbox, refuses one the agent can change, checks its layout and hashes it as it hashes
        the engagement plugin; its answer is registered as the open engagement's worker skill.
        Only with ``ORBITAL_WORKER_SKILL_SCOPE=external``. Returns the answer and whether the
        registration is new."""
        path = body.get("path")
        try:
            check_absolute_path(path, "path")
        except ValueError as exc:
            raise AuthorityError(ErrorCode.INVALID_REQUEST, f"{exc}.") from None
        engagement = self._store.open_engagement()
        if engagement is None:
            raise AuthorityError(ErrorCode.NO_ENGAGEMENT, "No engagement is open.")
        eid = engagement.engagement_id
        scope = self._launcher_scope()
        if scope is not WorkerSkillScope.EXTERNAL:
            shown = "not reported" if scope is None else scope.value
            raise AuthorityError(
                ErrorCode.SKILL_INSTALLATION_CONFLICT,
                f"The launcher's worker skill scope is {shown}; an installation is enrolled only "
                "with ORBITAL_WORKER_SKILL_SCOPE=external.",
                reason="scope_not_external",
            )
        with self._skill_lock:
            try:
                _, receipt = self._launcher.send(
                    LauncherCommandKind.ENROLL_SKILL, {"engagement_id": eid, "path": path}
                )
            except LinkError as exc:
                raise AuthorityError(
                    ErrorCode.LAUNCHER_UNREACHABLE,
                    f"The launcher could not be asked to enrol the installation: {exc}.",
                ) from None
            if receipt is None:
                raise AuthorityError(
                    ErrorCode.LAUNCHER_UNREACHABLE,
                    "The launcher's answer to the enrolment was lost; run the enrolment again.",
                )
            now = self._now()
            if receipt.state is not ReceiptState.APPLIED:
                self._record_skill_refusal(eid, receipt, now)
                raise _enrolment_refusal(receipt)
            answer = self._worker_answer(eid, receipt, now)
            if answer.plugin is None:
                raise AuthorityError(
                    ErrorCode.LAUNCHER_UNREACHABLE,
                    "The launcher's answer to the enrolment names no installation.",
                )
            with self._lock:
                installation, created = self._skills.register_worker(
                    answer, now, epoch=self._epoch.value, via=VIA_ENROLL
                )
        if installation is None:  # pragma: no cover - an answer naming a plugin registers it
            raise AuthorityError(ErrorCode.LAUNCHER_UNREACHABLE, "Nothing was registered.")
        return {"engagement_id": eid, "installation": installation.to_dict()}, created

    def ensure_worker_skill(
        self, engagement_id: str, *, refresh: bool = False
    ) -> SkillInstallation | None:
        """Register *engagement_id*'s worker skill from the launcher's answer to
        ``register_engagement`` (section 7.2), unless the launcher loads none (its hello reports
        scope ``off``, or no worker skill, as R1a's) or, without *refresh*, one is registered
        already. *refresh* asks the launcher even then, so a launcher that changed its scope or
        no longer holds the plugin (a restore) is registered as it is now. The launcher is
        called without the authority's lock; an earlier ``register_engagement`` it never
        answered is followed up first. A launcher that cannot be reached, whose answer is lost
        or that refuses changes nothing (a refusal is recorded in the timeline). Returns the
        active registration afterwards."""
        if self._launcher_scope() in (None, WorkerSkillScope.OFF):
            return self._skills.worker(engagement_id)
        with self._skill_lock:
            current = self._skills.worker(engagement_id)
            if current is not None and not refresh:
                return current
            try:
                receipt = self._registration_receipt(engagement_id)
            except LinkError as exc:
                LOG.info(
                    "the worker skill of engagement %s is not registered: %s", engagement_id, exc
                )
                return current
            if receipt is None:
                return current
            now = self._now()
            if receipt.state is not ReceiptState.APPLIED:
                self._record_skill_refusal(engagement_id, receipt, now)
                LOG.warning(
                    "the launcher refused register_engagement for engagement %s (%s)",
                    engagement_id,
                    receipt.reason or receipt.state.value,
                )
                return current
            try:
                answer = self._worker_answer(engagement_id, receipt, now)
            except AuthorityError as exc:
                LOG.warning("%s", exc.message)
                return current
            with self._lock:
                installation, _ = self._skills.register_worker(
                    answer, now, epoch=self._epoch.value, via=VIA_REGISTER
                )
            return installation

    def launcher_connected(self) -> None:
        """The launcher link (re)connected (the host service's upkeep, after the hello and the
        lease): the open engagement's worker skill is registered, or registered again as the
        launcher holds it now (section 7.2: "and on first connection for an older one")."""
        engagement = self._store.open_engagement()
        if engagement is not None:
            self._ensure_quietly(engagement.engagement_id, refresh=True)

    def _ensure_quietly(self, engagement_id: str, *, refresh: bool = False) -> None:
        """:meth:`ensure_worker_skill`, never raising: a failure is logged, and the next
        document or connection tries again."""
        try:
            self.ensure_worker_skill(engagement_id, refresh=refresh)
        except Exception:  # the caller's own work goes on; registration is retried later
            LOG.exception("could not register the worker skill of engagement %s", engagement_id)

    def _registration_receipt(self, engagement_id: str) -> CommandReceipt | None:
        """The launcher's answer to ``register_engagement`` for *engagement_id*: an earlier
        unanswered one asked for by its id (sent again while the launcher never received it),
        else a new one; ``None`` while the answer is lost."""
        launcher = self._launcher
        earlier = self._unanswered_command(LauncherCommandKind.REGISTER_ENGAGEMENT, engagement_id)
        if earlier is not None:
            status = launcher.command_status(earlier.command_id)
            if status is None:
                status = launcher.resend(earlier)
                if status is None:
                    return None
            if status.state is not ReceiptState.NOT_APPLIED:
                return status
        _, receipt = launcher.send(
            LauncherCommandKind.REGISTER_ENGAGEMENT, {"engagement_id": engagement_id}
        )
        return receipt

    def _unanswered_command(
        self, kind: LauncherCommandKind, engagement_id: str
    ) -> LauncherCommand | None:
        """The newest launcher command of *kind* for *engagement_id* still without an
        answer."""
        for row in reversed(self._store.unanswered_commands("launcher")):
            payload = row.document.get("payload")
            if (
                row.kind == kind.value
                and isinstance(payload, dict)
                and payload.get("engagement_id") == engagement_id
            ):
                try:
                    return LauncherCommand.from_dict(row.document)
                except ValueError:
                    return None
        return None

    def _worker_answer(
        self, engagement_id: str, receipt: CommandReceipt, now: datetime
    ) -> WorkerSkillAnswer:
        """An applied answer of the launcher as the worker skill it names for
        *engagement_id*; one that cannot be read is recorded and refused
        (``launcher_unreachable``, as R1a treats an invalid launcher answer)."""
        try:
            answer = WorkerSkillAnswer.from_dict(receipt.detail)
            if answer.engagement_id != engagement_id:
                raise ValueError("it answers for another engagement")
        except ValueError as exc:
            with self._lock, self._store.transaction():
                self._store.record(
                    "skill_registration_failed",
                    now,
                    epoch=self._epoch.value,
                    subject=engagement_id,
                    detail={
                        "command": receipt.kind,
                        "command_id": receipt.command_id,
                        "reason": "invalid_answer",
                    },
                )
            raise AuthorityError(
                ErrorCode.LAUNCHER_UNREACHABLE,
                f"The launcher's answer to {receipt.kind} is invalid: {exc}.",
            ) from None
        return answer

    def _record_skill_refusal(
        self, engagement_id: str, receipt: CommandReceipt, now: datetime
    ) -> None:
        with self._lock, self._store.transaction():
            self._store.record(
                "skill_registration_refused",
                now,
                epoch=self._epoch.value,
                subject=engagement_id,
                detail={
                    "command": receipt.kind,
                    "command_id": receipt.command_id,
                    "state": receipt.state.value,
                    "reason": receipt.reason,
                },
            )

    def _launcher_scope(self) -> WorkerSkillScope | None:
        """The launcher's worker skill scope from its hello (``None``: it reports none)."""
        facts = self._launcher.worker_skill
        return None if facts is None else facts.scope

    def _document_engagement(self, named: str | None) -> str | None:
        """Before the lock: the engagement a document will be for, the open one when it is
        *named* (or nothing is named), so its worker skill is registered first."""
        found = self._store.open_engagement()
        if found is None or (named is not None and named != found.engagement_id):
            return None
        return found.engagement_id

    def _prepare_document(self, named: str | None) -> str | None:
        """Before the lock: :meth:`_document_engagement`, its worker skill registered as the
        launcher holds it now (section 8.1: before any activation). The launcher answers with
        the plugin it will check at the activation, written again first if its files or its
        release changed, so the document lists what the activation will carry."""
        engagement_id = self._document_engagement(named)
        if engagement_id is not None:
            self._ensure_quietly(engagement_id, refresh=True)
        return engagement_id

    def _with_worker_skill(self, context: DecisionContext, engagement_id: str) -> DecisionContext:
        """*context* listing the engagement's registered worker skill by default (section
        8.1), under the lock."""
        skills = self._skills.document_skills(engagement_id, self._launcher_scope())
        return replace(context, skills=skills)

    def _worker_skill_view(
        self, answer: Mapping[str, Any], listed: Sequence[SkillEntry]
    ) -> dict[str, Any]:
        """Beside a document, outside the signed bytes: the skill it lists, the launcher's
        scope, and what the launcher found when it hashed the plugin for the context answer
        (``skill_problems``: the activation is refused, ``skill_files_changed``)."""
        problems = answer.get("skill_problems")
        return {
            "launcher_scope": None if (scope := self._launcher_scope()) is None else scope.value,
            "listed": [entry.to_dict() for entry in listed],
            "problems": [str(item) for item in problems] if isinstance(problems, list) else [],
        }

    def submit_task(
        self, submission: TaskSubmission, key: MessageAuthenticator | None
    ) -> tuple[TaskRecord, bool]:
        """Validate and take in a task. Returns the record and whether it was created now (an
        identical resubmission returns the record as it stands and creates nothing)."""
        if not isinstance(key, CoordinatorKey):
            raise AuthorityError(
                ErrorCode.UNAUTHORIZED,
                "The request was not signed with a coordinator credential.",
                task_id=submission.task_id,
            )
        fetched = None
        carries = None
        if self._store.task(submission.task_id) is None:
            # R2 (section 6.7): the credential guard's answer, once and before the relay is
            # asked, so a refused prompt costs no relay query and no attestation wait.
            carries = self._carries_credential(submission.prompt)
            if not carries:
                fetched = self._fetch_attested(submission.attested, f"task {submission.task_id}")
        with self._lock:
            now = self._now()
            with self._store.transaction():
                record, created = self._intake(submission, key, fetched, now, carries)
        if created and record.dispatch_state in WAITING_STATES:
            self._begin_dispatch(record.task_id)
        if created and record.attestation_id is not None:
            self.report_attestations()
        return record, created

    def _fetch_attested(self, attested: AttestedContent | None, what: str) -> _Fetched | None:
        """Ask the relay for the attestation of the submitted command (*what* names it in the
        log), outside the lock, waiting at most 5 s for it to appear."""
        engagement = self._store.open_engagement()
        if engagement is None or engagement.mode is not EngagementMode.BOUND:
            return None
        if attested is None or engagement.codex_thread_id is None:
            return None
        try:
            attestation = self._relay.attestation(
                engagement.codex_thread_id, attested.digest(), ATTESTATION_WAIT_SECONDS
            )
        except LinkError as exc:
            LOG.warning("attestation query for %s failed: %s", what, exc)
            return _Fetched(None, reachable=False)
        return _Fetched(attestation, reachable=True)

    def _intake(
        self,
        submission: TaskSubmission,
        key: CoordinatorKey,
        fetched: _Fetched | None,
        now: datetime,
        carries: bool | None = None,
    ) -> tuple[TaskRecord, bool]:
        task_id = submission.task_id
        # 1. An open engagement, named by the request; the credential still the live one.
        engagement = self._authorized_engagement(key, submission.engagement_id, task_id=task_id)
        eid = engagement.engagement_id
        bound = engagement.mode is EngagementMode.BOUND
        # 2. v1 submissions only on a compatibility engagement.
        if submission.api == 1 and bound:
            raise AuthorityError(
                ErrorCode.INVALID_REQUEST,
                "v1 submissions are not accepted on a thread-bound engagement; use "
                "orbital-bridge delegate.",
                task_id=task_id,
            )
        # 3. A known task id.
        payload = submission.payload_sha256()
        known = self._store.task(task_id)
        if known is not None:
            if known.payload_sha256 != payload:
                raise AuthorityError(
                    ErrorCode.TASK_ID_CONFLICT,
                    f"Task id {task_id} was already used for a different payload.",
                    task_id=task_id,
                )
            if submission.api == 1 and known.response_pruned:
                # A v1 record is never shown without its response (section 7.7, D15).
                raise AuthorityError(
                    ErrorCode.TASK_ID_CONFLICT,
                    f"Task id {task_id} was already used and its record has expired; a task "
                    "is never run twice.",
                    task_id=task_id,
                )
            return known, False
        if self._store.is_retired(task_id):
            raise AuthorityError(
                ErrorCode.TASK_ID_CONFLICT, f"Task id {task_id} is retired.", task_id=task_id
            )
        # R2 (section 6.7): a prompt carrying a credential the host holds is refused before
        # anything is persisted; it leaves only a refusal receipt (judged here if it was not
        # before the lock).
        if carries is None:
            carries = self._carries_credential(submission.prompt)
        if carries:
            self._keep_refusal(task_id, "task", payload, ErrorCode.PAYLOAD_CONTAINS_CREDENTIAL, now)
            raise self._credential_refusal(
                f"task {task_id}", CREDENTIAL_REFUSED_KEPT, task_id=task_id
            )
        if reserved_prefix(submission.prompt):
            raise AuthorityError(
                ErrorCode.INPUT_RESERVED_PREFIX,
                "The prompt's first line starts with a prefix Claude Code interprets locally "
                f"({', '.join(RESERVED_PREFIXES)}); reword it.",
                task_id=task_id,
            )
        if submission.follow_up_of is not None:
            self._require_follow_up(submission.follow_up_of, eid, task_id)
        # 4. Thread C's attestation, on a bound engagement.
        attestation = None
        if bound and submission.api == 2:
            if submission.expected_session_id is None:
                raise AuthorityError(
                    ErrorCode.INVALID_REQUEST,
                    "On a thread-bound engagement a task names its task id and the session and "
                    "revision it targets (--task-id, --session, --revision).",
                    task_id=task_id,
                )
            self._require_thread_hint(engagement, submission.thread_hint, task_id=task_id)
            attestation = self._attested(
                submission.attested,
                lambda attested: attested_problems(attested, submission),
                DELEGATE,
                "task",
                engagement,
                fetched,
                now,
                task_id=task_id,
            )
        # 5. The session and revision it names are current.
        selection = self._store.current_selection(eid)
        current: tuple[str | None, int] = (
            (None, 0) if selection is None else (selection.session_id, selection.revision)
        )
        expected = (submission.expected_session_id, submission.expected_selection_revision)
        if submission.expected_selection_revision is not None and expected != current:
            # R2 section 13 (K11): the refused brief's digest is kept 24 hours; a later
            # delegation of the same brief is marked in the timeline.
            self._keep_refusal(
                task_id, "task", submission.prompt_sha256, ErrorCode.STALE_SELECTION, now
            )
            raise AuthorityError(
                ErrorCode.STALE_SELECTION,
                f"The task targets session {expected[0]} at revision {expected[1]}; the "
                f"selection is now {current[0]} at revision {current[1]}.",
                task_id=task_id,
            )
        # 6. The working state admits a task.
        working = self._working(engagement, selection)
        refusal = working.state.task_refusal
        if refusal is not None or selection is None:
            code, reason = refusal if refusal is not None else (ErrorCode.NO_SELECTION, None)
            if working.state is WorkingState.HELD or working.reason == REPORT_CAPACITY:
                reason = working.reason
            raise AuthorityError(code, _refusal_message(working), task_id=task_id, reason=reason)
        # 6a. R3 (section 5.4): in interactive mode the terminal takes the delegation, or nothing
        # does.
        interactive = self._interactive_refusal(eid)
        if interactive is not None:
            raise AuthorityError(
                interactive,
                _interactive_message(interactive, "nothing falls back to headless"),
                task_id=task_id,
            )
        # 7. The links are up and the CLI mode is qualified.
        self._require_links(bound=bound, task_id=task_id)
        # 8. Intake, with the capsule's intake values (R2 section 6.5).
        codex_skill = submission.codex_skill
        record = TaskRecord(
            task_id=task_id,
            status=TaskStatus.RUNNING,
            engagement_id=eid,
            claude_session_id=selection.session_id,
            selection_revision=selection.revision,
            origin=TaskOrigin.V1_SUBMIT if submission.api == 1 else TaskOrigin.DELEGATE,
            prompt_sha256=submission.prompt_sha256,
            payload_sha256=payload,
            execution_timeout_seconds=submission.execution_timeout_seconds,
            dispatch_state=DispatchState.ACCEPTED,
            accepted_at=now,
            authorization_epoch=self._epoch.value,
            thread_hint=submission.thread_hint,
            attestation_id=None if attestation is None else attestation.attestation_id,
            credential_generation=key.generation,
            brief_bytes=len(encode_text(submission.prompt)),
            worker_skill=intake_worker_skill(
                self._launcher.worker_skill,
                self._store.active_worker_installation(eid),
                submission.worker_skill,
            ),
            codex_skill=None
            if codex_skill is None
            else replace(codex_skill, check=self._codex_skill_check(eid, codex_skill)),
            worker_reports_enabled=submission.worker_reports,
            follow_up_of=submission.follow_up_of,
        )
        # R2 (section 6.6, D18): the task's reservation, held now when the check passes;
        # otherwise the task is deferred until a stream's release leaves room for it. D20: a
        # task holding its reservation is deferred all the same while the store, measured now,
        # does not admit it (``store_physical``), until a later measurement does.
        check = self._capacity.check()
        deferral = None
        if not check.fits:
            deferral = TaskDeferral(DeferralReason.REPORT_CAPACITY, check.holders, now)
        elif not self._store_admits():
            deferral = TaskDeferral(DeferralReason.STORE_PHYSICAL, (), now)
        if deferral is not None:
            record = record.with_changes(dispatch_state=DispatchState.DEFERRED, deferred=deferral)
        if attestation is not None:
            self._consume(attestation, "task", task_id, current, now)
        self._store.put_task(record, prompt=submission.prompt)
        self._capacity.open(task_id, eid, now, held=check.fits)
        self._store.record(
            "task_accepted",
            now,
            epoch=self._epoch.value,
            subject=task_id,
            detail={
                "origin": record.origin.value,
                "claude_session_id": selection.session_id,
                "selection_revision": selection.revision,
                "prompt_bytes": len(encode_text(submission.prompt)),
                "attestation_id": record.attestation_id,
                "credential_generation": key.generation,
                "worker_skill": record.worker_skill.mode.value,
                "worker_reports": record.worker_reports_enabled,
                "codex_skill_check": None
                if record.codex_skill is None or record.codex_skill.check is None
                else record.codex_skill.check.value,
                "follow_up_of": record.follow_up_of,
            },
        )
        self._mark_redelegation(record, now)
        if record.deferred is not None:
            self._note_deferral(record.task_id, None, record.deferred, now)
        return record, True

    def _require_follow_up(self, follow_up_of: str, engagement_id: str, task_id: str) -> None:
        """R2 section 6.3: a follow-up names a settled task of the same engagement, never itself
        (``follow_up_not_settled``)."""
        earlier = None if follow_up_of == task_id else self._store.task(follow_up_of)
        if earlier is not None and earlier.engagement_id == engagement_id and earlier.is_settled:
            return
        if follow_up_of == task_id:
            why = "a task cannot follow itself up"
        elif earlier is None or earlier.engagement_id != engagement_id:
            why = f"no task {follow_up_of} is known on this engagement"
        else:
            why = f"task {follow_up_of} has not settled"
        raise AuthorityError(
            ErrorCode.FOLLOW_UP_NOT_SETTLED,
            f"A follow-up names a settled task of this engagement; {why}.",
            task_id=task_id,
        )

    def _codex_skill_check(self, engagement_id: str, skill: CodexSkill) -> SkillCheck:
        """R2 section 6.5's ``codex_skill.check``: ``match`` when an active Codex
        registration of the engagement has the install id and revision the delegation names;
        ``mismatch`` otherwise. Advisory: it refuses nothing."""
        found = self._store.active_installation_of(engagement_id, skill.install_id)
        if (
            found is not None
            and found.agent is SkillAgent.CODEX
            and found.revision == (skill.revision)
        ):
            return SkillCheck.MATCH
        return SkillCheck.MISMATCH

    def _attested(
        self,
        attested: AttestedContent | None,
        problems: Callable[[AttestedContent], list[str]],
        operation: str,
        what: str,
        engagement: Engagement,
        fetched: _Fetched | None,
        now: datetime,
        *,
        task_id: str | None = None,
    ) -> Attestation:
        """Section 8.1 step 1.4 for the *what* (a task, a request, a withdrawal) Codex sent:
        thread C's unconsumed, still valid attestation of exactly the attested *operation*
        command, which *problems* finds describing it."""
        if attested is None:
            raise AuthorityError(
                ErrorCode.ATTESTATION_MISSING,
                f"A {what} on a thread-bound engagement needs thread C's attestation of the "
                "exact command; the request carries no attested content.",
                task_id=task_id,
            )
        differences = problems(attested)
        if differences:
            raise AuthorityError(
                ErrorCode.ATTESTATION_MISSING,
                f"The attested command does not describe this {what} ("
                + ", ".join(differences)
                + ").",
                task_id=task_id,
            )
        if fetched is None or not fetched.reachable:
            raise AuthorityError(
                ErrorCode.RELAY_UNREACHABLE,
                "The relay could not be asked for the command's attestation.",
                task_id=task_id,
            )
        attestation = fetched.attestation
        if attestation is None:
            raise AuthorityError(
                ErrorCode.ATTESTATION_MISSING,
                "Thread C's relay has no attestation of this command.",
                task_id=task_id,
            )
        if attestation.codex_thread_id != engagement.codex_thread_id:
            raise AuthorityError(
                ErrorCode.ATTESTATION_MISSING,
                "The attestation is from another Codex thread.",
                task_id=task_id,
            )
        if attestation.content_digest != attested.digest() or attestation.operation != operation:
            raise AuthorityError(
                ErrorCode.ATTESTATION_MISSING,
                "The attestation is of another command.",
                task_id=task_id,
            )
        consumed = self._store.attestation_use(attestation.attestation_id) is not None
        if consumed or attestation.state is not AttestationState.UNCONSUMED:
            raise AuthorityError(
                ErrorCode.ATTESTATION_MISSING,
                "The attestation was already consumed.",
                task_id=task_id,
            )
        if not attestation.valid_at(now):
            raise AuthorityError(
                ErrorCode.ATTESTATION_MISSING,
                "The attestation is no longer valid: the command's output already went back to "
                "the model.",
                task_id=task_id,
            )
        return attestation

    def _authorized_engagement(
        self, key: CoordinatorKey, named: str | None, *, task_id: str | None = None
    ) -> Engagement:
        """Section 8.1 step 1.1: the open engagement, the credential still its live one, and
        the engagement the request names, if it names one."""
        engagement = self._store.open_engagement()
        if engagement is None:
            raise AuthorityError(ErrorCode.NO_ENGAGEMENT, "No engagement is open.", task_id=task_id)
        eid = engagement.engagement_id
        if key.engagement_id != eid or key.generation != engagement.credential_generation:
            raise AuthorityError(
                ErrorCode.AUTHORITY_REVOKED,
                "The coordinator credential this request was signed with is no longer live.",
                task_id=task_id,
            )
        if named is not None and named != eid:
            raise AuthorityError(
                ErrorCode.ENGAGEMENT_MISMATCH,
                f"The request names engagement {named}; {eid} is open.",
                task_id=task_id,
            )
        return engagement

    def _require_thread_hint(
        self, engagement: Engagement, hint: str | None, *, task_id: str | None = None
    ) -> None:
        """A thread hint, when the CLI sends one, names the engagement's Codex thread."""
        if hint is not None and hint != engagement.codex_thread_id:
            raise AuthorityError(
                ErrorCode.CODEX_THREAD_MISMATCH,
                "The request's thread hint is not the engagement's Codex thread.",
                task_id=task_id,
            )

    def _consume(
        self,
        attestation: Attestation,
        bound_kind: str,
        bound_id: str,
        target: tuple[str | None, int],
        now: datetime,
    ) -> None:
        """Section 8.1 step 1.8: the attestation consumed and bound to what it authorized
        (*target*: the session and revision it was issued against)."""
        self._store.insert_attestation_use(
            AttestationUse(
                attestation_id=attestation.attestation_id,
                codex_thread_id=attestation.codex_thread_id,
                content_digest=attestation.content_digest,
                bound_kind=bound_kind,
                bound_id=bound_id,
                session_id=target[0],
                selection_revision=target[1],
                consumed_at=now,
                reported_at=None,
            )
        )
        self._store.record(
            "attestation_consumed",
            now,
            epoch=self._epoch.value,
            subject=attestation.attestation_id,
            detail={"bound_kind": bound_kind, "bound_id": bound_id},
        )

    def _require_links(self, *, bound: bool, task_id: str | None) -> None:
        if not self._launcher.up:
            raise AuthorityError(
                ErrorCode.LAUNCHER_UNREACHABLE, "The launcher is unreachable.", task_id=task_id
            )
        if not self._executor.up:
            raise AuthorityError(
                ErrorCode.EXECUTOR_UNREACHABLE, "The executor is unreachable.", task_id=task_id
            )
        if bound and not self._relay.up:
            raise AuthorityError(
                ErrorCode.RELAY_UNREACHABLE, "The relay is unreachable.", task_id=task_id
            )
        if not self._launcher.qualified():
            raise AuthorityError(
                ErrorCode.RELEASE_GATE_UNQUALIFIED,
                "The launcher's CLI mode is not qualified for real briefs (D32).",
                task_id=task_id,
            )

    def report_attestations(self) -> int:
        """Report every consumption the relay has not acknowledged, idempotently by
        attestation id; returns how many remain unreported."""
        remaining = self._store.unreported_attestation_uses()
        for use in list(remaining):
            try:
                status = self._relay.report_consumed(
                    use.attestation_id, use.bound_kind, use.bound_id
                )
            except LinkError as exc:
                LOG.info("attestation %s not reported yet: %s", use.attestation_id, exc)
                break
            if status in FINAL_REPORT_REFUSALS:
                LOG.warning(
                    "the relay refused the consumption report of attestation %s (%s); "
                    "its ledger does not show this consumption",
                    use.attestation_id,
                    status,
                )
            elif status != 200:
                LOG.info("attestation %s not reported yet: status %s", use.attestation_id, status)
                break
            with self._store.transaction():
                self._store.mark_attestation_reported(use.attestation_id, self._now())
            remaining.remove(use)
        return len(remaining)

    # --- replies (R2 sections 6.3 and 7.1) -------------------------------------------------

    def submit_reply(
        self, task_id: str, request: ReplyRequest, key: MessageAuthenticator | None
    ) -> tuple[int, dict[str, Any]]:
        """``POST /v2/tasks/<id>/replies`` (R2 section 6.3): Codex's reply to a worker's
        question, looked up first by its id (D19) and, for an id neither the host nor the
        executor holds, judged by the closure rules and accepted with its ``deliver_reply`` in
        one transaction. The command is sent once before the answer, so a reply the executor
        stored at once shows ``forwarded``. Returns the status (``202`` accepted now, ``200``
        the original's receipt) and the answer, ``{"event", "receipt"}`` or ``{"receipt"}``."""
        if not isinstance(key, CoordinatorKey):
            raise AuthorityError(
                ErrorCode.UNAUTHORIZED,
                "The request was not signed with a coordinator credential.",
                task_id=task_id,
            )
        reply_id = request.reply_id
        self._count_sending(reply_id, 1)
        try:
            while True:
                prior = self._reply_prior(task_id, request)
                with self._lock:
                    now = self._now()
                    with self._store.transaction():
                        outcome = self._take_reply(task_id, request, key, prior, now)
                if outcome is not None:
                    break
            if outcome.command is not None:
                outcome = self._forward_once(reply_id, outcome.command, outcome)
        finally:
            self._count_sending(reply_id, -1)
        if outcome.attested:
            self.report_attestations()
        return outcome.status, outcome.document

    def _count_sending(self, reply_id: str, change: int) -> None:
        with self._sending_lock:
            count = self._sending.get(reply_id, 0) + change
            if count > 0:
                self._sending[reply_id] = count
            else:
                self._sending.pop(reply_id, None)

    def _reply_may_be_lost(self, task: TaskRecord) -> bool:
        """Whether a reply to *task* may have been recorded and then lost by a restore of the
        host's store (R2 section 6.3; R1a section 8.6 row 6): never here; the reconciling
        authority says so once it detected a restore."""
        return False

    def _reply_prior(self, task_id: str, request: ReplyRequest) -> _ReplyPrior:
        """What judging a reply needs from other components, asked for with no lock held: the
        executor's receipt for the reply id when the host holds the reply (its stronger facts),
        when the task is no longer running, or when a restore may have lost the reply's
        record; and, for an id the host does not hold on a running task, the relay's
        attestation."""
        task = self._store.task(task_id)
        if task is None:
            return _ReplyPrior()
        known = self._store.reply(request.reply_id) is not None
        prior = _ReplyPrior(found_task=True, known=known)
        if known or task.is_settled or self._reply_may_be_lost(task):
            try:
                receipt = self._executor.reply_receipt(request.reply_id)
            except LinkError as exc:
                LOG.info("the executor could not be asked for reply %s: %s", request.reply_id, exc)
                prior = replace(prior, asked=True)
            else:
                prior = replace(prior, asked=True, reachable=True, receipt=receipt)
        if not known and not task.is_settled:
            # R2 (section 6.7): the credential guard's answer, before the relay is asked.
            carries = self._carries_credential(request.body)
            prior = replace(prior, carries=carries)
            if not carries:
                fetched = self._fetch_attested(request.attested, f"reply {request.reply_id}")
                prior = replace(prior, fetched=fetched)
        return prior

    def _take_reply(
        self,
        task_id: str,
        request: ReplyRequest,
        key: CoordinatorKey,
        prior: _ReplyPrior,
        now: datetime,
    ) -> _ReplyOutcome | None:
        """Judge and record a reply, under the lock in the caller's transaction (R2 section
        6.3); ``None`` when *prior* was asked for in another state and must be asked for
        again."""
        engagement = self._authorized_engagement(key, request.engagement_id, task_id=task_id)
        task = self._store.task(task_id)
        if task is None or task.engagement_id != engagement.engagement_id:
            raise AuthorityError(
                ErrorCode.UNKNOWN_TASK,
                f"No task with id {task_id} is known on this engagement.",
                task_id=task_id,
            )
        known = self._store.reply(request.reply_id)
        asking = known is not None or task.is_settled or self._reply_may_be_lost(task)
        stale = (
            not prior.found_task
            or prior.known != (known is not None)
            or (asking and not prior.asked)
        )
        if stale:
            return None
        if known is not None:
            return self._duplicate_reply(known, engagement, task, request, prior)
        if asking:
            found = self._reply_at_executor(engagement, task, request, prior, now)
            if found is not None:
                return found
        return self._accept_reply(engagement, task, request, prior, now)

    def _duplicate_reply(
        self,
        known: ReplyRow,
        engagement: Engagement,
        task: TaskRecord,
        request: ReplyRequest,
        prior: _ReplyPrior,
    ) -> _ReplyOutcome:
        """A reply id the host holds (D19): with the same engagement, task, question and body it
        is the original, whose receipt is returned in any task state with the stronger facts
        the executor's receipt states, needing no attestation; with any other, a conflict."""
        held = (
            known.engagement_id,
            known.task_id,
            known.question_event_id,
            known.body_sha256,
            known.body_bytes,
        )
        sent = (
            engagement.engagement_id,
            task.task_id,
            request.question_event_id,
            request.body_sha256,
            request.body_bytes,
        )
        if held != sent:
            raise AuthorityError(
                ErrorCode.REPLY_ID_CONFLICT,
                f"Reply id {request.reply_id} was already used for another task, question or body.",
                task_id=task.task_id,
            )
        receipt = ReplyReceipt.from_dict(known.document)
        if prior.receipt is not None:
            receipt = self._events.merge_receipt(known.reply_id, prior.receipt) or receipt
        return _ReplyOutcome(200, {"receipt": receipt.to_dict()})

    def _reply_at_executor(
        self,
        engagement: Engagement,
        task: TaskRecord,
        request: ReplyRequest,
        prior: _ReplyPrior,
        now: datetime,
    ) -> _ReplyOutcome | None:
        """A reply id the host never recorded, for a task no longer running or one whose
        replies a restore may have lost, looked up at the executor (R2 sections 6.3, 7.2): its
        receipt for the same fields is imported as evidence and returned; one for other fields
        is a conflict, never a match. ``None``: the executor holds no such reply and the
        closure rules judge it, unless a restore may have lost it, when its outcome is
        unknown."""
        task_id = task.task_id
        if not prior.reachable:
            raise AuthorityError(
                ErrorCode.EXECUTOR_UNREACHABLE,
                f"The executor could not be asked whether it holds reply {request.reply_id}, "
                "and a reply's outcome is never guessed; send the same reply again.",
                task_id=task_id,
            )
        executor = prior.receipt
        if executor is None:
            if self._reply_may_be_lost(task):
                raise AuthorityError(
                    ErrorCode.REPLY_OUTCOME_UNKNOWN,
                    f"A restore of the host's records may have lost reply {request.reply_id}, "
                    "and the executor holds no receipt for it: its later effect is unknown. "
                    "Nothing was delivered.",
                    task_id=task_id,
                )
            return None
        bound = (
            engagement.engagement_id,
            task_id,
            request.question_event_id,
            request.reply_id,
            request.body_sha256,
            request.body_bytes,
        )
        if executor.bound != bound:
            raise AuthorityError(
                ErrorCode.REPLY_ID_CONFLICT,
                f"The executor holds reply {request.reply_id} for another engagement, task, "
                "question or body.",
                task_id=task_id,
            )
        other = self._store.reply_to(request.question_event_id)
        if other is not None:
            raise AuthorityError(
                ErrorCode.QUESTION_ANSWERED,
                f"The executor holds reply {request.reply_id}, but the host holds reply "
                f"{other.reply_id} to question {request.question_event_id}; a question has "
                "one reply.",
                task_id=task_id,
            )
        try:
            receipt = self._events.import_reply(task, request, engagement.engagement_id, executor)
        except ReplyConflictError as exc:
            raise AuthorityError(ErrorCode.REPLY_ID_CONFLICT, str(exc), task_id=task_id) from None
        self._store.record(
            "reply_imported",
            now,
            epoch=self._epoch.value,
            subject=request.reply_id,
            detail={
                "task_id": task_id,
                "question_event_id": request.question_event_id,
                "body_bytes": request.body_bytes,
                "executor_instance_id": executor.instance_id,
                "executor_epoch": executor.epoch,
                "level": receipt.level.value,
            },
        )
        return _ReplyOutcome(200, {"receipt": receipt.to_dict()})

    def _accept_reply(
        self,
        engagement: Engagement,
        task: TaskRecord,
        request: ReplyRequest,
        prior: _ReplyPrior,
        now: datetime,
    ) -> _ReplyOutcome:
        """The closure rules for a reply id neither side holds, then its acceptance (R2 section
        6.3): the task running and not activating, its question known and unanswered, and on a
        thread-bound engagement thread C's attestation of the exact command; then, in the
        caller's transaction, its ``deliver_reply`` recorded, its event and row, its question
        answered and the attestation consumed. A refused reply records nothing and never
        starts anything: only an explicit follow-up does. R2 (section 6.7): first, a reply
        carrying a credential the host holds is refused, and leaves no receipt."""
        task_id = task.task_id
        carries = prior.carries
        if carries is None:
            carries = self._carries_credential(request.body)
        if carries:
            raise self._credential_refusal(
                f"reply {request.reply_id} to task {task_id}", CREDENTIAL_REFUSED, task_id=task_id
            )
        if task.is_settled:
            raise AuthorityError(
                ErrorCode.TASK_SETTLED,
                f"Task {task_id} has settled; a reply no longer reaches it, and nothing was "
                "delivered. To carry its work on, delegate a follow-up: orbital-bridge "
                f"delegate --follow-up-of {task_id}",
                task_id=task_id,
            )
        self._refuse_while_activating(engagement, task_id)
        question_id = request.question_event_id
        question = self._store.question(question_id)
        if question is None or question.task_id != task_id:
            raise AuthorityError(
                ErrorCode.QUESTION_NOT_FOUND,
                f"Task {task_id} has asked no question {question_id} that the host knows.",
                task_id=task_id,
            )
        answered = self._store.reply_to(question_id)
        if answered is not None:
            raise AuthorityError(
                ErrorCode.QUESTION_ANSWERED,
                f"Question {question_id} already has reply {answered.reply_id}; a question has "
                "one reply.",
                task_id=task_id,
            )
        attestation = None
        if engagement.mode is EngagementMode.BOUND:
            self._require_thread_hint(engagement, request.thread_hint, task_id=task_id)
            attestation = self._attested(
                request.attested,
                lambda attested: reply_attested_problems(attested, task_id, request),
                REPLY,
                "reply",
                engagement,
                prior.fetched,
                now,
                task_id=task_id,
            )
        if self._at_floor():
            # R2 section 6.6 (D20): below the free-space floor only settlement, receipts and
            # lifecycle events are written; nothing of the reply is recorded.
            raise AuthorityError(
                ErrorCode.STORAGE_UNAVAILABLE,
                "The host store's volume is below its free-space floor, which is kept for "
                "settlement, receipts and lifecycle events; the reply was not accepted and "
                "nothing was delivered. Send it again, with the same reply id, later.",
                task_id=task_id,
            )
        if not self._executor.up:
            raise AuthorityError(
                ErrorCode.EXECUTOR_UNREACHABLE,
                "The executor is unreachable; the reply was not accepted.",
                task_id=task_id,
            )
        delivery = DeliverReply(
            task_id=task_id,
            reply_id=request.reply_id,
            question_event_id=question_id,
            body=request.body,
            engagement_id=engagement.engagement_id,
        )
        try:
            command = self._executor.record(ExecutorCommandKind.DELIVER_REPLY, delivery.to_dict())
        except LinkError as exc:
            raise AuthorityError(
                ErrorCode.EXECUTOR_UNREACHABLE,
                f"The reply's forward could not be recorded: {exc}.",
                task_id=task_id,
            ) from None
        try:
            event, receipt = self._events.accept_reply(
                task, request, engagement.engagement_id, command.command_id
            )
        except PayloadTooLargeError as exc:
            raise AuthorityError(
                ErrorCode.PAYLOAD_TOO_LARGE, f"The reply is too large: {exc}.", task_id=task_id
            ) from None
        except ReplyConflictError as exc:
            raise AuthorityError(ErrorCode.REPLY_ID_CONFLICT, str(exc), task_id=task_id) from None
        if attestation is not None:
            target = (task.claude_session_id, task.selection_revision)
            self._consume(attestation, REPLY, request.reply_id, target, now)
        self._store.record(
            "reply_accepted",
            now,
            epoch=self._epoch.value,
            subject=request.reply_id,
            detail={
                "task_id": task_id,
                "question_event_id": question_id,
                "body_bytes": request.body_bytes,
                "command_id": command.command_id,
                "attestation_id": None if attestation is None else attestation.attestation_id,
            },
        )
        return _ReplyOutcome(
            202,
            {"event": event.to_dict(), "receipt": receipt.to_dict()},
            command=command,
            attested=attestation is not None,
        )

    def _refuse_while_activating(self, engagement: Engagement, task_id: str) -> None:
        """R1a section 8.4: during ``activating`` and while an ``activation_uncertain`` hold is
        open, worker replies are refused, with the code and reason a task gets then."""
        eid = engagement.engagement_id
        transition = self._store.open_transition(eid)
        if transition is not None and not is_waiting(transition):
            raise AuthorityError(
                ErrorCode.SERVER_BUSY,
                f"Session transition {transition.transition_id} is activating; a reply is "
                "accepted once it has closed.",
                task_id=task_id,
                reason=WorkingState.ACTIVATING.value,
            )
        for hold in self._open_holds(eid):
            if hold.kind is HoldKind.ACTIVATION_UNCERTAIN:
                raise AuthorityError(
                    ErrorCode.SELECTION_HELD,
                    "A session activation's outcome is uncertain; a reply is accepted once you "
                    "have resolved its hold.",
                    task_id=task_id,
                    reason=hold.kind.value,
                )

    def _forward_once(
        self, reply_id: str, command: ExecutorCommand, outcome: _ReplyOutcome
    ) -> _ReplyOutcome:
        """An accepted reply's ``deliver_reply``, sent once its acceptance has committed, and
        the executor's answer recorded: *outcome* with the receipt as it then stands. An
        answer lost, or one the store could not record, leaves the forward unconfirmed for the
        forwarder."""
        try:
            answer = self._executor.resend(command, record=False)
        except LinkError as exc:
            LOG.warning("the executor's answer for reply %s is not a receipt: %s", reply_id, exc)
            return outcome
        if answer is None:
            return outcome
        try:
            receipt = self._apply_forward(reply_id, answer, first=True)
        except StorageUnavailableError as exc:
            LOG.warning("the forward of reply %s was not recorded: %s", reply_id, exc)
            return outcome
        if receipt is None:
            return outcome
        return replace(outcome, document={**outcome.document, "receipt": receipt.to_dict()})

    def _apply_forward(
        self, reply_id: str, answer: CommandReceipt, *, first: bool
    ) -> ReplyReceipt | None:
        """The executor's answer to a reply's ``deliver_reply``, recorded in one transaction with
        what it implies (R2 sections 6.2, 6.3): the command's receipt, and the reply's forward,
        its event and its level. An executor of another epoch answers ``epoch_superseded``
        and applies nothing: after the *first* send, the only one, nothing was applied
        anywhere; to the forwarder, whose earlier send's answer was lost, it shows only that
        the epoch the command was recorded under has ended, so the reply's outcome is
        unknown."""
        with self._lock, self._store.transaction():
            if answer.state is not ReceiptState.APPLYING:
                self._store.record_receipt(answer.command_id, answer.to_dict(), self._now())
            if not first and answer.reason == ErrorCode.EPOCH_SUPERSEDED.value:
                return self._events.forward_unknown(
                    reply_id, answer.command_id, DeliveryRefusal.HISTORY_UNKNOWN.value
                )
            return self._events.forward_answered(reply_id, answer)

    def forward_replies(self) -> None:
        """The forwarder (R2 sections 6.2, 6.3), run by the host service's replies thread: the
        ``deliver_reply`` of every reply whose forward is unconfirmed, and whose submission is
        not in flight, is asked for by its id (``GET /x1/commands/<id>``), never replaced by a
        new command. The same command is sent again only when the executor has no record of
        it under the epoch it was recorded with, where no record means never received;
        otherwise the reply's outcome is unknown. A pass ends at the first failure to reach
        the executor."""
        executor = self._executor
        if not executor.up:
            return
        for row in self._store.unanswered_commands("executor"):
            if row.kind != ExecutorCommandKind.DELIVER_REPLY.value:
                continue
            reply = self._unconfirmed_reply(row)
            if reply is None:
                continue
            try:
                answer = executor.command_status(row.command_id, record=False)
                if answer is None:
                    answer = self._resend_reply(row, reply)
            except LinkError as exc:
                LOG.info("the forward of reply %s stays unconfirmed: %s", reply.reply_id, exc)
                return
            if answer is not None:
                self._apply_forward(reply.reply_id, answer, first=False)

    def _unconfirmed_reply(self, row: CommandRow) -> ReplyRow | None:
        """The reply *row*'s ``deliver_reply`` carries, when this command's forward of it is
        still unconfirmed and no submission of it is in flight."""
        payload = row.document.get("payload")
        reply_id = payload.get("reply_id") if isinstance(payload, Mapping) else None
        if not isinstance(reply_id, str):
            return None
        with self._sending_lock:
            if reply_id in self._sending:
                return None
        reply = self._store.reply(reply_id)
        if reply is None:
            return None
        try:
            forwarding = ReplyReceipt.from_dict(reply.document).forwarding
        except ValueError as exc:
            LOG.warning("the receipt of reply %s cannot be read: %s", reply_id, exc)
            return None
        if (
            forwarding.state is not ForwardingState.UNCONFIRMED
            or forwarding.command_id != row.command_id
        ):
            return None
        return reply

    def _resend_reply(self, row: CommandRow, reply: ReplyRow) -> CommandReceipt | None:
        """The executor has no record of *row*'s ``deliver_reply``. Under the epoch the command
        was recorded with, it never received it: the same command (same id, same sequence) is
        sent again, its body put back from the reply's row. Under another, the absence proves
        nothing (R2 section 7.2): the reply's outcome is recorded unknown. Returns the
        executor's answer, or ``None`` when there is none to record."""
        facts = self._executor.facts
        if facts is None or facts.epoch != row.receiver_epoch:
            self._forward_unknown(reply, row, DeliveryRefusal.HISTORY_UNKNOWN.value)
            return None
        if reply.body is None:
            self._forward_unknown(reply, row, "body_unavailable")
            return None
        try:
            command = command_to_send(row.document, reply.body)
        except ValueError as exc:
            LOG.warning("the command of reply %s cannot be sent again: %s", reply.reply_id, exc)
            self._forward_unknown(reply, row, "command_unreadable")
            return None
        return self._executor.resend(command, record=False)

    def _forward_unknown(self, reply: ReplyRow, row: CommandRow, reason: str) -> None:
        with self._lock:
            self._events.forward_unknown(reply.reply_id, row.command_id, reason)

    def reply_document(self, task_id: str, reply_id: str, *, wait: float) -> dict[str, Any]:
        """A reply's receipt (R2 section 7.1), waiting up to *wait* seconds for it to change,
        with no lock held while it waits, and ``host_instance_id``, as on every read;
        ``unknown_task``, or ``reply_not_found`` for a reply the host does not hold for that
        task."""
        self.task(task_id)
        receipt = self._events.read_receipt(task_id, reply_id, wait=wait)
        if receipt is None:
            raise AuthorityError(
                ErrorCode.REPLY_NOT_FOUND,
                f"The host holds no reply {reply_id} for task {task_id}.",
                task_id=task_id,
            )
        return {
            "task_id": task_id,
            "host_instance_id": self._epoch.host_instance_id,
            "receipt": receipt.to_dict(),
        }

    # --- requests (sections 6.3, 8.1 and 8.3) ----------------------------------------------

    def propose_request(
        self, submission: RequestSubmission, key: MessageAuthenticator | None
    ) -> tuple[dict[str, Any], bool]:
        """``POST /v2/session-requests``: validate and record Codex's request (section 8.1's
        steps 1, 3, 4 and 5, then section 8.3's request checks). Returns its answer and whether
        it was created now: an identical resubmission returns the request as it stands and
        consumes nothing."""
        if not isinstance(key, CoordinatorKey):
            raise AuthorityError(
                ErrorCode.UNAUTHORIZED, "The request was not signed with a coordinator credential."
            )
        fetched = None
        carries = None
        if self._store.request(submission.request_id) is None:
            # R2 (section 6.7): the credential guard's answer, before the relay is asked.
            carries = self._carries_credential(submission.brief, submission.purpose)
            if not carries:
                fetched = self._fetch_attested(
                    submission.attested, f"request {submission.request_id}"
                )
        with self._lock:
            now = self._now()
            self._refresh_requests(now)
            with self._store.transaction():
                request, created = self._request_intake(submission, key, fetched, now, carries)
            answer = self._request_answer(request)
        if created and request.attestation_id is not None:
            self.report_attestations()
        return answer, created

    def _request_intake(
        self,
        submission: RequestSubmission,
        key: CoordinatorKey,
        fetched: _Fetched | None,
        now: datetime,
        carries: bool | None = None,
    ) -> tuple[SessionRequest, bool]:
        request_id = submission.request_id
        # 1. An open engagement, named by the request; the credential still the live one.
        engagement = self._authorized_engagement(key, submission.engagement_id)
        eid = engagement.engagement_id
        bound = engagement.mode is EngagementMode.BOUND
        # 3. A known request id.
        payload = submission.payload_sha256()
        known = self._store.request(request_id)
        if known is not None:
            if known.content_digest != payload:
                raise AuthorityError(
                    ErrorCode.REQUEST_ID_CONFLICT,
                    f"Request id {request_id} was already used for a different request.",
                )
            return known, False
        if self._store.is_retired(request_id):
            raise AuthorityError(
                ErrorCode.REQUEST_ID_CONFLICT, f"Request id {request_id} is retired."
            )
        # R2 (section 6.7): a brief or purpose carrying a credential the host holds is refused
        # before anything is persisted; it leaves only a refusal receipt.
        if carries is None:
            carries = self._carries_credential(submission.brief, submission.purpose)
        if carries:
            self._keep_refusal(
                request_id, "request", payload, ErrorCode.PAYLOAD_CONTAINS_CREDENTIAL, now
            )
            raise self._credential_refusal(f"request {request_id}", CREDENTIAL_REFUSED_KEPT)
        # 4. Thread C's attestation, on a bound engagement.
        attestation = None
        if bound:
            if submission.expected_selection_revision is None:
                raise AuthorityError(
                    ErrorCode.INVALID_REQUEST,
                    "On a thread-bound engagement a request names its request id and the "
                    "selection it starts from (--request-id, --session, --revision; --revision 0 "
                    "alone while no session is selected).",
                )
            self._require_thread_hint(engagement, submission.thread_hint)
            attestation = self._attested(
                submission.attested,
                lambda attested: request_attested_problems(attested, submission),
                PROPOSE_OPERATIONS[submission.kind],
                "request",
                engagement,
                fetched,
                now,
            )
        # 5. The selection it starts from is current.
        selection = self._store.current_selection(eid)
        current: tuple[str | None, int] = (
            (None, 0) if selection is None else (selection.session_id, selection.revision)
        )
        expected = (submission.expected_session_id, submission.expected_selection_revision)
        if submission.expected_selection_revision is not None and expected != current:
            raise AuthorityError(
                ErrorCode.STALE_SELECTION,
                f"The request starts from session {expected[0]} at revision {expected[1]}; the "
                f"selection is now {current[0]} at revision {current[1]}.",
            )
        # Section 8.3: a next input the first task can take, and a switch's target.
        if len(encode_text(submission.brief)) > MAX_BRIEF_BYTES:
            raise AuthorityError(
                ErrorCode.PAYLOAD_TOO_LARGE, f"The brief exceeds {MAX_BRIEF_BYTES} bytes."
            )
        if reserved_prefix(submission.brief):
            raise AuthorityError(
                ErrorCode.INPUT_RESERVED_PREFIX,
                "The brief's first line starts with a prefix Claude Code interprets locally "
                f"({', '.join(RESERVED_PREFIXES)}); reword it.",
            )
        if submission.target_session_id is not None:
            self._require_switch_target(submission.target_session_id, eid, selection)
        # One open request per engagement.
        open_request = self._store.open_request(eid)
        if open_request is not None:
            raise AuthorityError(
                ErrorCode.REQUEST_PENDING,
                f"Request {open_request.request_id} is open ({open_request.state}); one request "
                "is open at a time.",
            )
        # Intake: the ids the documents will name, the expiry, the attestation consumed.
        new_session_id = None
        if submission.kind is RequestKind.CREATE_AND_SELECT:
            new_session_id = self._fresh_session_id()
            self._store.put_session(
                ClaudeSession(
                    new_session_id,
                    eid,
                    SessionOrigin.CREATED,
                    submission.purpose,
                    SessionState.RESERVED,
                    now,
                )
            )
            self._store.record(
                "session_reserved",
                now,
                epoch=self._epoch.value,
                subject=new_session_id,
                detail={"request_id": request_id},
            )
        request = SessionRequest(
            request_id=request_id,
            engagement_id=eid,
            thread_hint=submission.thread_hint,
            attestation_id=None if attestation is None else attestation.attestation_id,
            kind=submission.kind,
            purpose=submission.purpose,
            target_session_id=submission.target_session_id,
            brief=submission.brief,
            brief_sha256=submission.brief_sha256,
            first_task_id=new_task_id(),
            execution_timeout_seconds=submission.execution_timeout_seconds,
            expected_session_id=current[0],
            expected_selection_revision=current[1],
            state=RequestState.PENDING,
            created_at=now,
            request_expires_at=now + REQUEST_LIFETIME,
            content_digest=payload,
            new_session_id=new_session_id,
        )
        if attestation is not None:
            self._consume(attestation, "request", request_id, current, now)
        self._store.put_request(request)
        self._store.record(
            "request_created",
            now,
            epoch=self._epoch.value,
            subject=request_id,
            detail={
                "kind": request.kind.value,
                "target_session_id": request.target_id,
                "expected_session_id": request.expected_session_id,
                "expected_selection_revision": request.expected_selection_revision,
                "brief_bytes": request.brief_bytes,
                "first_task_id": request.first_task_id,
                "attestation_id": request.attestation_id,
                "credential_generation": key.generation,
            },
        )
        return request, True

    def request_status(self, request_id: str) -> dict[str, Any]:
        """``GET /v2/session-requests/<id>``: the request (without its brief) and, once you
        decided it, your decision: its verdict and state and, for an approval, the signed
        cutoff and the approval's expiry."""
        with self._lock:
            self._refresh_requests(self._now())
            request = self._store.request(request_id)
            if request is None:
                # R2 (section 6.7, D14): the refusal receipt kept for the id, for 24 hours.
                receipt = self._served_receipt(request_id, "request")
                if receipt is not None:
                    return {
                        "request_id": request_id,
                        "refused": receipt.code,
                        "at": format_time(receipt.refused_at),
                        "payload_sha256": receipt.payload_sha256,
                    }
                raise AuthorityError(
                    ErrorCode.REQUEST_NOT_FOUND, f"No request with id {request_id} is known."
                )
            return self._request_answer(request)

    def _request_answer(self, request: SessionRequest) -> dict[str, Any]:
        return {"request": request.summary(), "decision": self._decision_summary(request)}

    def withdraw_request(
        self, withdrawal: RequestWithdrawal, key: MessageAuthenticator | None
    ) -> dict[str, Any]:
        """``POST /v2/session-requests/<id>/withdraw``: Codex's attested ``propose withdraw``
        closes a pending or approved request until the authority to end A is recorded
        (section 8.3), its waiting transition and a create's reserved id with it. A request
        already withdrawn answers as it stands (nothing consumed)."""
        if not isinstance(key, CoordinatorKey):
            raise AuthorityError(
                ErrorCode.UNAUTHORIZED, "The request was not signed with a coordinator credential."
            )
        rid = withdrawal.request_id
        known = self._store.request(rid)
        fetched = None
        if known is not None and known.state is not RequestState.WITHDRAWN:
            fetched = self._fetch_attested(withdrawal.attested, f"the withdrawal of request {rid}")
        with self._lock:
            now = self._now()
            self._refresh_requests(now)
            with self._store.transaction():
                request, consumed = self._withdraw(withdrawal, key, fetched, now)
            answer = self._request_answer(request)
        if consumed:
            self.report_attestations()
        return answer

    def _withdraw(
        self,
        withdrawal: RequestWithdrawal,
        key: CoordinatorKey,
        fetched: _Fetched | None,
        now: datetime,
    ) -> tuple[SessionRequest, bool]:
        rid = withdrawal.request_id
        engagement = self._authorized_engagement(key, withdrawal.engagement_id)
        request = self._store.request(rid)
        if request is None or request.engagement_id != engagement.engagement_id:
            raise AuthorityError(
                ErrorCode.REQUEST_NOT_FOUND,
                f"No request with id {rid} is known on this engagement.",
            )
        if request.state is RequestState.WITHDRAWN:
            return request, False
        if not request.state.is_open:
            raise AuthorityError(
                ErrorCode.REQUEST_NOT_PENDING, f"Request {rid} is {request.state}; it is closed."
            )
        transition = (
            None if request.transition_id is None else self._store.transition(request.transition_id)
        )
        if transition is not None and transition.event.authority_recorded:
            raise AuthorityError(
                ErrorCode.REQUEST_NOT_PENDING,
                f"The host has recorded its authority to end the current session for request "
                f"{rid} (transition {transition.transition_id}); it can no longer be withdrawn.",
            )
        consumed = False
        if engagement.mode is EngagementMode.BOUND:
            self._require_thread_hint(engagement, withdrawal.thread_hint)
            attestation = self._attested(
                withdrawal.attested,
                lambda attested: withdrawal_problems(attested, rid),
                WITHDRAW_OPERATION,
                "withdrawal",
                engagement,
                fetched,
                now,
            )
            start = (request.expected_session_id, request.expected_selection_revision)
            self._consume(attestation, "withdrawal", rid, start, now)
            consumed = True
        closed = self._close_request(
            request, RequestState.WITHDRAWN, now, "withdrawn", closure=TransitionClosure.WITHDRAWN
        )
        return closed, consumed

    def _refresh_requests(self, now: datetime) -> None:
        """Close the open request that time or the selection has ended (section 6.3, D13): a
        pending one past its expiry (``expired``) or whose source selection is no longer current
        (``stale``); an approved one whose transition still waits for the authority to end A
        (``is_waiting``), once its signed cutoff (``cutoff_passed``) or its approval's expiry
        (``expired``) has passed, its transition closed with it. Called under the lock; a
        store that cannot be written leaves it for the next call."""
        engagement = self._store.open_engagement()
        if engagement is None:
            return
        request = self._store.open_request(engagement.engagement_id)
        if request is None:
            return
        ending = self._request_ending(request, engagement, now)
        if ending is None:
            return
        state, closure, reason = ending
        try:
            with self._store.transaction():
                self._close_request(request, state, now, reason, closure=closure)
        except StorageUnavailableError as exc:
            LOG.warning("request %s not closed yet (%s): %s", request.request_id, reason, exc)

    def _request_ending(
        self, request: SessionRequest, engagement: Engagement, now: datetime
    ) -> tuple[RequestState, TransitionClosure, str] | None:
        if request.state is RequestState.PENDING:
            if now >= request.request_expires_at:
                return RequestState.EXPIRED, TransitionClosure.EXPIRED, "request_expired"
            selection = self._store.current_selection(engagement.engagement_id)
            current = (None, 0) if selection is None else (selection.session_id, selection.revision)
            if current != (request.expected_session_id, request.expected_selection_revision):
                return RequestState.STALE, TransitionClosure.STALE, "selection_changed"
            return None
        if request.state is not RequestState.APPROVED or request.transition_id is None:
            return None
        transition = self._store.transition(request.transition_id)
        if transition is None or not is_waiting(transition):
            return None
        decision = self._recorded_decision(request.decision_id)
        if decision is None or decision.first_task is None:
            return None
        if now >= decision.first_task.execution_cutoff_at:
            return RequestState.CUTOFF_PASSED, TransitionClosure.CUTOFF_PASSED, "cutoff_passed"
        if now >= decision.approval_expires_at:
            return RequestState.EXPIRED, TransitionClosure.EXPIRED, "approval_expired"
        return None

    def _close_request(
        self,
        request: SessionRequest,
        state: RequestState,
        now: datetime,
        reason: str,
        *,
        closure: TransitionClosure = TransitionClosure.CANCELLED,
        **changes: Any,
    ) -> SessionRequest:
        """Close an open request in *state*: its transition, if it still waits for the
        authority to end A (``is_waiting``), with *closure*, and a create's reserved session
        id retired (D31). Call it in a transaction."""
        if request.state is RequestState.APPROVED and request.transition_id is not None:
            transition = self._store.transition(request.transition_id)
            if transition is not None and is_waiting(transition):
                self._close_transition(transition, closure, now, reason)
        if request.new_session_id is not None:
            reserved = self._store.session(request.new_session_id)
            if reserved is not None and reserved.state is SessionState.RESERVED:
                self._store.retire(request.new_session_id, "session", reason, now)
                self._store.put_session(reserved.with_state(SessionState.RETIRED))
        closed = request.with_state(state, reason=reason, **changes)
        self._store.put_request(closed)
        self._store.record(
            "request_closed",
            now,
            epoch=self._epoch.value,
            subject=request.request_id,
            detail={"state": state.value, "reason": reason},
        )
        return closed

    def _decision_summary(self, request: SessionRequest) -> dict[str, Any] | None:
        """Your decision on *request* as Codex reads it: no brief, no context."""
        if request.decision_id is None:
            return None
        row = self._store.decision(request.decision_id)
        decision = self._recorded_decision(request.decision_id)
        if row is None or decision is None:
            return None
        first = decision.first_task
        cutoff = None if first is None else format_time(first.execution_cutoff_at)
        return {
            "decision_id": row.decision_id,
            "verdict": row.verdict,
            "state": row.state,
            "decided_at": format_time(decision.decided_at),
            "execution_cutoff_at": cutoff,
            "approval_expires_at": format_time(decision.approval_expires_at),
        }

    def _recorded_decision(self, decision_id: str | None) -> OperatorDecision | None:
        row = None if decision_id is None else self._store.decision(decision_id)
        return None if row is None else OperatorDecision.from_bytes(row.document)

    def _require_switch_target(
        self, session_id: str, engagement_id: str, selection: SelectionRow | None
    ) -> None:
        """A switch names a known ``available`` session of the engagement other than the
        current one (section 8.3)."""
        known = self._store.session(session_id)
        if known is None or known.engagement_id != engagement_id:
            raise AuthorityError(
                ErrorCode.SESSION_NOT_FOUND, f"Session {session_id} is not one of this engagement."
            )
        if selection is not None and selection.session_id == session_id:
            raise AuthorityError(
                ErrorCode.INVALID_REQUEST, f"Session {session_id} is already selected."
            )
        if not known.state.is_selectable:
            raise AuthorityError(
                ErrorCode.INVALID_REQUEST,
                f"Session {session_id} is {known.state}; a switch names an available session.",
            )

    # --- decision documents (section 6.4) ------------------------------------------------

    def issue_document(self, order: Mapping[str, Any]) -> dict[str, Any]:
        """``POST /v2/operator/decision-documents``: the canonical document for a change you
        initiate, recorded as issued, for ``orbital-control`` to display and sign."""
        operation_text = _order_text(order, "operation")
        try:
            operation = DecisionOperation(operation_text)
        except ValueError:
            raise AuthorityError(
                ErrorCode.DECISION_UNSUPPORTED, f"Operation {operation_text!r} is not implemented."
            ) from None
        decision_id, decided_by = _order_identity(order)
        match operation:
            case DecisionOperation.ENGAGEMENT_CREATE:
                return self._issue_engagement_create(order, decision_id, decided_by)
            case DecisionOperation.ENGAGEMENT_CLOSE | DecisionOperation.CREDENTIAL_ROTATE:
                return self._issue_engagement_change(operation, order, decision_id, decided_by)
            case DecisionOperation.SELECT_EXISTING:
                return self._issue_select(order, decision_id, decided_by)
            case DecisionOperation.CREATE:
                return self._issue_create(order, decision_id, decided_by)
            case DecisionOperation.CANCEL_DEFERRED:
                return self._issue_cancel(order, decision_id, decided_by)
            case DecisionOperation.RECOVER_RESOLVE:
                return self._issue_resolve(order, decision_id, decided_by)
        raise AuthorityError(
            ErrorCode.DECISION_UNSUPPORTED,
            f"A {operation} document is not available from this host service yet.",
        )

    def answer_document(self, request_id: str, order: Mapping[str, Any]) -> dict[str, Any]:
        """``GET /v2/operator/decision-documents/<request id>``: the canonical document
        answering a pending request, recorded as issued, for ``orbital-control`` to display and
        sign (section 6.4). An approval names a fresh transition id, which the request records
        (only the latest document can be applied), and the first task's cutoff: by default the
        duration Codex asked for, counted from now and rounded up to the minute, or, for a
        request a restart superseded, the superseded decision's cutoff. The approval expires by
        default 30 minutes from now, never after the cutoff (D13)."""
        decision_id, decided_by = _order_identity(order)
        verdict_text = order.get("verdict") or DecisionVerdict.APPROVE.value
        try:
            verdict = DecisionVerdict(verdict_text)
        except ValueError:
            raise AuthorityError(
                ErrorCode.INVALID_REQUEST, "verdict must be approve or deny."
            ) from None
        known = self._store.request(request_id)
        if known is None:
            raise AuthorityError(
                ErrorCode.REQUEST_NOT_FOUND, f"No request with id {request_id} is known."
            )
        context = None
        sources = None
        answer: dict[str, Any] = {}
        if verdict is DecisionVerdict.APPROVE:
            included = _included_instructions(order.get("instructions"))
            # The worker skill registered, and the launcher's account of the target's context,
            # before the lock.
            target = known.target_session_id
            engagement_id = self._prepare_document(known.engagement_id)
            try:
                answer = self._launcher.context(target, engagement=engagement_id)
            except LinkError as exc:
                raise AuthorityError(
                    ErrorCode.LAUNCHER_UNREACHABLE,
                    f"The launcher could not describe the target's context: {exc}.",
                ) from None
            context, sources = context_from_launcher(answer, target, included)
        with self._lock:
            now = self._now()
            self._refresh_requests(now)
            request = self._store.request(request_id)
            if request is None or request.state is not RequestState.PENDING:
                state = "unknown" if request is None else request.state.value
                raise AuthorityError(
                    ErrorCode.REQUEST_NOT_PENDING,
                    f"Request {request_id} is not pending (it is {state}).",
                )
            engagement = self._require_engagement(request.engagement_id)
            eid = engagement.engagement_id
            operation = REQUEST_OPERATIONS[request.kind]
            if verdict is DecisionVerdict.DENY:
                return self._render(
                    OperatorDecision(
                        decision_id=decision_id,
                        operation=operation,
                        verdict=DecisionVerdict.DENY,
                        engagement_id=eid,
                        authorization_epoch=self._epoch.value,
                        approval_expires_at=_approval_time(order, now, None),
                        decided_by=decided_by,
                        decided_at=now,
                        request_id=request_id,
                    ),
                    now,
                )
            if request.target_session_id is not None:
                self._require_switch_target(
                    request.target_session_id, eid, self._store.current_selection(eid)
                )
            self._require_synchronized()
            if context is not None:
                context = self._with_worker_skill(context, eid)
            cutoff = _cutoff_time(order, now, self._default_cutoff(request))
            approval = _approval_time(order, now, cutoff)
            transition_id = self._fresh_transition_id()
            decision = OperatorDecision(
                decision_id=decision_id,
                operation=operation,
                verdict=DecisionVerdict.APPROVE,
                engagement_id=eid,
                authorization_epoch=self._epoch.value,
                approval_expires_at=approval,
                decided_by=decided_by,
                decided_at=now,
                request_id=request_id,
                transition_id=transition_id,
                source=DecisionSource(
                    engagement.codex_thread_id,
                    request.expected_session_id,
                    request.expected_selection_revision,
                ),
                target=DecisionTarget(
                    request.kind is RequestKind.CREATE_AND_SELECT, request.target_id
                ),
                purpose=request.purpose,
                brief=request.brief,
                brief_sha256=request.brief_sha256,
                brief_bytes=request.brief_bytes,
                context=context,
                first_task=FirstTask(request.first_task_id, cutoff),
            )
            with self._store.transaction():
                rendered = self._render(decision, now)
                self._store.put_request(replace(request, transition_id=transition_id))
        rendered["instruction_sources"] = sources
        rendered["worker_skill"] = self._worker_skill_view(
            answer, () if context is None else context.skills
        )
        return rendered

    def _default_cutoff(self, request: SessionRequest) -> timedelta | datetime:
        """D13: the duration Codex asked for or, once a restart superseded your decision, that
        decision's cutoff (a restart never moves it)."""
        if request.superseded_decision_ids:
            superseded = self._recorded_decision(request.superseded_decision_ids[-1])
            if superseded is not None and superseded.first_task is not None:
                return superseded.first_task.execution_cutoff_at
        return timedelta(seconds=request.execution_timeout_seconds)

    def extension_document(self, task_id: str, order: Mapping[str, Any]) -> dict[str, Any]:
        """``GET /v2/operator/decision-documents/extension?task=&to=``: the canonical
        ``extend_deadline`` for a running task, recorded as issued (section 6.6): the task's
        dispatch, the deadline it has now (the one you saw) and ``to``, the new one. The
        approval expires by default 30 minutes from now, never after ``to`` (not capped at the
        current deadline, so a signature arriving after it is refused ``deadline_passed``, as
        section 6.6 names it). An extension section 6.6 would refuse is refused here already."""
        decision_id, decided_by = _order_identity(order)
        to = _order_time(order.get("to"), "to")
        with self._lock:
            now = self._now()
            task = self.task(task_id)
            dispatch_id, deadline = self._extension_refusal(task, None, now)
            if to <= deadline:
                raise AuthorityError(
                    ErrorCode.INVALID_REQUEST,
                    f"to must be later than the task's deadline, {format_time(deadline)}.",
                    task_id=task_id,
                )
            decision = OperatorDecision(
                decision_id=decision_id,
                operation=DecisionOperation.EXTEND_DEADLINE,
                verdict=DecisionVerdict.APPROVE,
                engagement_id=task.engagement_id,
                authorization_epoch=self._epoch.value,
                approval_expires_at=_approval_time(order, now, to),
                decided_by=decided_by,
                decided_at=now,
                extension=ExtensionSpec(task_id, dispatch_id, deadline, to),
            )
            return self._render(decision, now)

    def _issue_engagement_create(
        self, order: Mapping[str, Any], decision_id: str, decided_by: str
    ) -> dict[str, Any]:
        mode_text = _order_text(order, "mode")
        try:
            mode = EngagementMode(mode_text)
        except ValueError:
            raise AuthorityError(
                ErrorCode.INVALID_REQUEST, "mode must be 'bound' or 'compatibility'."
            ) from None
        thread = _order_optional_text(order, "codex_thread_id")
        label = _order_optional_text(order, "label")
        workdir = _order_optional_text(order, "workdir") or self._launcher_project_root()
        try:
            spec = EngagementSpec(mode, thread, workdir, label)
        except ValueError as exc:
            raise AuthorityError(ErrorCode.INVALID_REQUEST, f"Invalid engagement: {exc}.") from None
        relay_thread = self._relay.codex_thread_id if self._relay.up else None
        if mode is EngagementMode.BOUND and relay_thread is not None and relay_thread != thread:
            raise AuthorityError(
                ErrorCode.CODEX_THREAD_MISMATCH,
                f"The relay owns Codex thread {relay_thread}, not {thread}.",
            )
        with self._lock:
            now = self._now()
            if self._store.open_engagement() is not None:
                raise AuthorityError(ErrorCode.ENGAGEMENT_EXISTS, "An engagement is already open.")
            approval = _approval_time(order, now, None)
            return self._render(
                OperatorDecision(
                    decision_id=decision_id,
                    operation=DecisionOperation.ENGAGEMENT_CREATE,
                    verdict=DecisionVerdict.APPROVE,
                    engagement_id=new_id(),
                    authorization_epoch=self._epoch.value,
                    approval_expires_at=approval,
                    decided_by=decided_by,
                    decided_at=now,
                    engagement=spec,
                ),
                now,
            )

    def _issue_engagement_change(
        self,
        operation: DecisionOperation,
        order: Mapping[str, Any],
        decision_id: str,
        decided_by: str,
    ) -> dict[str, Any]:
        with self._lock:
            now = self._now()
            engagement = self._require_engagement(_order_optional_text(order, "engagement_id"))
            approval = _approval_time(order, now, None)
            return self._render(
                OperatorDecision(
                    decision_id=decision_id,
                    operation=operation,
                    verdict=DecisionVerdict.APPROVE,
                    engagement_id=engagement.engagement_id,
                    authorization_epoch=self._epoch.value,
                    approval_expires_at=approval,
                    decided_by=decided_by,
                    decided_at=now,
                ),
                now,
            )

    def _issue_cancel(
        self, order: Mapping[str, Any], decision_id: str, decided_by: str
    ) -> dict[str, Any]:
        """``cancel_deferred``'s document (section 8.4 step 2): it names the request and its
        approved transition while that transition waits for the authority to end its source.
        After the authority nothing is issued (``transition_pending``): the drain stands, and
        the abort is the control."""
        request_id = _order_text(order, "request_id")
        if not is_uuid(request_id):
            raise AuthorityError(ErrorCode.INVALID_REQUEST, "request_id must be a canonical UUID.")
        with self._lock:
            now = self._now()
            self._refresh_requests(now)
            request = self._store.request(request_id)
            if request is None:
                raise AuthorityError(
                    ErrorCode.REQUEST_NOT_FOUND, f"No request with id {request_id} is known."
                )
            transition = (
                None
                if request.transition_id is None
                else self._store.transition(request.transition_id)
            )
            if (
                request.state is not RequestState.APPROVED
                or transition is None
                or not transition.is_open
            ):
                raise AuthorityError(
                    ErrorCode.REQUEST_NOT_PENDING,
                    f"Request {request_id} has no approved change waiting "
                    f"(it is {request.state.value}).",
                )
            if not is_waiting(transition):
                raise AuthorityError(
                    ErrorCode.TRANSITION_PENDING,
                    f"Transition {transition.transition_id} holds the authority to end its "
                    f"source ({transition.event.value}); the drain stands. Abort the "
                    "transition instead (orbital-control transition abort).",
                )
            return self._render(
                OperatorDecision(
                    decision_id=decision_id,
                    operation=DecisionOperation.CANCEL_DEFERRED,
                    verdict=DecisionVerdict.APPROVE,
                    engagement_id=request.engagement_id,
                    authorization_epoch=self._epoch.value,
                    approval_expires_at=_approval_time(order, now, None),
                    decided_by=decided_by,
                    decided_at=now,
                    request_id=request_id,
                    transition_id=transition.transition_id,
                ),
                now,
            )

    def _issue_resolve(
        self, order: Mapping[str, Any], decision_id: str, decided_by: str
    ) -> dict[str, Any]:
        """``recover_resolve``'s document: the hold and your resolution. This base authority
        resolves an ``activation_uncertain`` hold as ``discard`` only (section 8.4 step 8); the
        recovery reconciler, which the host runs, overrides it for ``adopt`` and the other
        holds."""
        hold_id = _order_text(order, "hold_id")
        resolution = _order_text(order, "resolution")
        if not is_uuid(hold_id):
            raise AuthorityError(ErrorCode.INVALID_REQUEST, "hold_id must be a canonical UUID.")
        check_resolution(resolution)
        with self._lock:
            now = self._now()
            _, transition = self._uncertain_hold(hold_id)
            return self._render(
                OperatorDecision(
                    decision_id=decision_id,
                    operation=DecisionOperation.RECOVER_RESOLVE,
                    verdict=DecisionVerdict.APPROVE,
                    engagement_id=transition.engagement_id,
                    authorization_epoch=self._epoch.value,
                    approval_expires_at=_approval_time(order, now, None),
                    decided_by=decided_by,
                    decided_at=now,
                    hold_id=hold_id,
                    resolution=resolution,
                ),
                now,
            )

    def _issue_select(
        self, order: Mapping[str, Any], decision_id: str, decided_by: str
    ) -> dict[str, Any]:
        session_id = _order_text(order, "session_id")
        if not is_uuid(session_id):
            raise AuthorityError(ErrorCode.INVALID_REQUEST, "session_id must be a canonical UUID.")
        brief = _order_text(order, "brief")
        brief_bytes = encode_text(brief)
        if len(brief_bytes) > MAX_BRIEF_BYTES:
            raise AuthorityError(
                ErrorCode.PAYLOAD_TOO_LARGE, f"The brief exceeds {MAX_BRIEF_BYTES} bytes."
            )
        purpose = _order_optional_text(order, "purpose")
        # R2 (section 6.7): your brief is a prompt too; one carrying a credential the host holds
        # is refused before anything is recorded, and leaves no receipt.
        if self._carries_credential(brief, purpose or ""):
            raise self._credential_refusal(f"decision {decision_id}'s brief", CREDENTIAL_REFUSED)
        included = _included_instructions(order.get("instructions"))
        # The worker skill registered, and the launcher's account of the session, before the
        # lock.
        engagement_id = self._prepare_document(_order_optional_text(order, "engagement_id"))
        try:
            answer = self._launcher.context(session_id, engagement=engagement_id)
        except LinkError as exc:
            raise AuthorityError(
                ErrorCode.LAUNCHER_UNREACHABLE,
                f"The launcher could not describe the session's context: {exc}.",
            ) from None
        context, sources = context_from_launcher(answer, session_id, included)
        with self._lock:
            now = self._now()
            engagement = self._require_engagement(_order_optional_text(order, "engagement_id"))
            eid = engagement.engagement_id
            self._require_quiet(engagement)
            selection = self._store.current_selection(eid)
            if selection is not None and selection.session_id == session_id:
                raise AuthorityError(
                    ErrorCode.INVALID_REQUEST, f"Session {session_id} is already selected."
                )
            known = self._store.session(session_id)
            if known is not None and known.state is SessionState.RETIRED:
                raise AuthorityError(
                    ErrorCode.SESSION_NOT_FOUND, f"Session {session_id} is retired."
                )
            if purpose is None:
                purpose = known.purpose if known is not None and known.purpose else DEFAULT_PURPOSE
            self._require_synchronized()
            context = self._with_worker_skill(context, eid)
            cutoff = _cutoff_time(order, now)
            approval = _approval_time(order, now, cutoff)
            decision = OperatorDecision(
                decision_id=decision_id,
                operation=DecisionOperation.SELECT_EXISTING,
                verdict=DecisionVerdict.APPROVE,
                engagement_id=eid,
                authorization_epoch=self._epoch.value,
                approval_expires_at=approval,
                decided_by=decided_by,
                decided_at=now,
                transition_id=self._fresh_transition_id(),
                source=DecisionSource(
                    engagement.codex_thread_id,
                    None if selection is None else selection.session_id,
                    0 if selection is None else selection.revision,
                ),
                target=DecisionTarget(False, session_id),
                purpose=purpose,
                brief=brief,
                brief_sha256=sha256_hex(brief_bytes),
                brief_bytes=len(brief_bytes),
                context=context,
                first_task=FirstTask(new_task_id(), cutoff),
            )
            rendered = self._render(decision, now)
        rendered["instruction_sources"] = sources
        rendered["worker_skill"] = self._worker_skill_view(answer, context.skills)
        return rendered

    def _issue_create(
        self, order: Mapping[str, Any], decision_id: str, decided_by: str
    ) -> dict[str, Any]:
        """A ``create`` you initiate: a fresh session, its id allocated here, selected with the
        brief as its first task (section 6.4); the context is what a new session would load."""
        brief = _order_text(order, "brief")
        brief_bytes = encode_text(brief)
        if len(brief_bytes) > MAX_BRIEF_BYTES:
            raise AuthorityError(
                ErrorCode.PAYLOAD_TOO_LARGE, f"The brief exceeds {MAX_BRIEF_BYTES} bytes."
            )
        purpose = _order_optional_text(order, "purpose")
        if purpose is None or not purpose.strip():
            raise AuthorityError(
                ErrorCode.INVALID_REQUEST, "A new session needs its purpose (--purpose)."
            )
        # R2 (section 6.7): as for a selection's brief.
        if self._carries_credential(brief, purpose):
            raise self._credential_refusal(f"decision {decision_id}'s brief", CREDENTIAL_REFUSED)
        included = _included_instructions(order.get("instructions"))
        # The worker skill registered, and the launcher's account of a new session's context,
        # before the lock.
        engagement_id = self._prepare_document(_order_optional_text(order, "engagement_id"))
        try:
            answer = self._launcher.context(None, engagement=engagement_id)
        except LinkError as exc:
            raise AuthorityError(
                ErrorCode.LAUNCHER_UNREACHABLE,
                f"The launcher could not describe a new session's context: {exc}.",
            ) from None
        context, sources = context_from_launcher(answer, None, included)
        with self._lock:
            now = self._now()
            engagement = self._require_engagement(_order_optional_text(order, "engagement_id"))
            eid = engagement.engagement_id
            self._require_quiet(engagement)
            selection = self._store.current_selection(eid)
            self._require_synchronized()
            context = self._with_worker_skill(context, eid)
            cutoff = _cutoff_time(order, now)
            approval = _approval_time(order, now, cutoff)
            decision = OperatorDecision(
                decision_id=decision_id,
                operation=DecisionOperation.CREATE,
                verdict=DecisionVerdict.APPROVE,
                engagement_id=eid,
                authorization_epoch=self._epoch.value,
                approval_expires_at=approval,
                decided_by=decided_by,
                decided_at=now,
                transition_id=self._fresh_transition_id(),
                source=DecisionSource(
                    engagement.codex_thread_id,
                    None if selection is None else selection.session_id,
                    0 if selection is None else selection.revision,
                ),
                target=DecisionTarget(True, self._fresh_session_id()),
                purpose=purpose,
                brief=brief,
                brief_sha256=sha256_hex(brief_bytes),
                brief_bytes=len(brief_bytes),
                context=context,
                first_task=FirstTask(new_task_id(), cutoff),
            )
            rendered = self._render(decision, now)
        rendered["instruction_sources"] = sources
        rendered["worker_skill"] = self._worker_skill_view(answer, context.skills)
        return rendered

    def _fresh_session_id(self) -> str:
        """An id no session of this store has had (B, allocated with the document)."""
        while True:
            candidate = new_id()
            if self._store.session(candidate) is None and not self._store.is_retired(candidate):
                return candidate

    def _render(self, decision: OperatorDecision, now: datetime) -> dict[str, Any]:
        """Record *decision*'s canonical bytes as issued and return them for signing."""
        decision_id = decision.decision_id
        if (
            self._store.issued(decision_id) is not None
            or self._store.decision(decision_id) is not None
            or self._store.is_retired(decision_id)
        ):
            raise AuthorityError(
                ErrorCode.DECISION_INVALID, f"Decision id {decision_id} was already used."
            )
        raw = decision.canonical_bytes()
        if len(raw) > MAX_DOCUMENT_BYTES:
            raise AuthorityError(
                ErrorCode.PAYLOAD_TOO_LARGE,
                f"The document would exceed {MAX_DOCUMENT_BYTES} bytes.",
            )
        # A transition's document reserves its id (never reused); a cancellation only names
        # the approved X it cancels, so its row reserves nothing.
        reserved = decision.transition_id if decision.operation.is_transition else None
        with self._store.transaction():
            self._store.insert_issued(
                IssuedDocument(
                    decision_id=decision_id,
                    operation=decision.operation.value,
                    epoch=self._epoch.value,
                    request_id=decision.request_id,
                    transition_id=reserved,
                    issued_at=now,
                    document=raw,
                )
            )
            self._store.record(
                "document_issued",
                now,
                epoch=self._epoch.value,
                subject=decision_id,
                detail={
                    "operation": decision.operation.value,
                    "transition_id": decision.transition_id,
                    "bytes": len(raw),
                },
            )
        return {
            "decision_id": decision_id,
            "operation": decision.operation.value,
            "transition_id": decision.transition_id,
            "document": encode_base64(raw),
        }

    def _fresh_transition_id(self) -> str:
        while True:
            candidate = new_id()
            if not self._store.transition_id_used(candidate):
                return candidate

    def _launcher_project_root(self) -> str:
        facts = self._launcher.facts
        root = None if facts is None else facts.document.get("project_root")
        if not isinstance(root, str) or not root.startswith("/"):
            raise AuthorityError(
                ErrorCode.LAUNCHER_UNREACHABLE,
                "The launcher's project root is unknown; give the engagement's workdir.",
            )
        return root

    # --- decisions (section 8.3) ---------------------------------------------------------

    def apply_decision(
        self,
        raw: bytes,
        signature: str,
        *,
        only: DecisionOperation | None = None,
    ) -> dict[str, Any]:
        """``POST /v2/operator/decisions``: verify a signed document and apply it once. A known
        decision id with the same bytes returns the stored response (which never repeats a
        credential's secret)."""
        try:
            first = self._verifier.authenticate(
                raw, signature, store=self._store, epoch=self._epoch.value, now=self._now()
            )
        except DecisionRefusedError as exc:
            self._record_refusal(raw, exc.code)
            raise AuthorityError(exc.code, exc.message) from None
        if isinstance(first, Replay):
            return first.response
        if only is not None and first.decision.operation is not only:
            raise AuthorityError(
                ErrorCode.INVALID_REQUEST, f"This route takes a signed {only} document only."
            )
        qualified = self._launcher.qualified()
        if first.decision.operation is DecisionOperation.RECOVER_RESOLVE:
            # Reconciliation by X comes first (section 8.4 step 8), before the lock.
            try:
                self._reconcile_resolution(first.decision)
            except AuthorityError as exc:
                self._record_refusal(raw, exc.code)
                raise
        with self._lock:
            self._refresh_requests(self._now())
            try:
                applied = self._apply_checked(first, qualified)
            except DecisionRefusedError as exc:
                self._record_refusal(raw, exc.code)
                raise AuthorityError(exc.code, exc.message) from None
            except AuthorityError as exc:
                self._record_refusal(raw, exc.code)
                raise
            if isinstance(applied, Replay):
                return applied.response
            if applied.key_changed:
                self._reload_key()
        self.drive_transitions()
        if first.decision.operation is DecisionOperation.ENGAGEMENT_CREATE:
            # R2 section 7.2: the worker plugin is written when the engagement is created.
            self._ensure_quietly(first.decision.engagement_id)
        if first.decision.operation is DecisionOperation.EXTEND_DEADLINE:
            self._begin_extension(first.decision.decision_id)
        if first.decision.operation is DecisionOperation.RECOVER_RESOLVE:
            self._retire_discarded(applied.stored)
        return applied.shown

    def _apply_checked(self, first: AuthenticatedDecision, qualified: bool) -> _Applied | Replay:
        now = self._now()
        with self._store.transaction():
            checked = self._verifier.check(
                first, store=self._store, epoch=self._epoch.value, now=now, mode_qualified=qualified
            )
            if isinstance(checked, Replay):
                return checked
            decision = checked.decision
            applied = self._apply(checked, now)
            self._store.insert_decision(
                DecisionRow(
                    decision_id=decision.decision_id,
                    operation=decision.operation.value,
                    verdict=decision.verdict.value,
                    engagement_id=decision.engagement_id,
                    request_id=decision.request_id,
                    transition_id=decision.transition_id,
                    epoch=decision.authorization_epoch,
                    decided_by=decision.decided_by,
                    decided_at=decision.decided_at,
                    key_fingerprint=checked.fingerprint,
                    received_at=now,
                    state=applied.state,
                    document=checked.raw,
                    signature=checked.signature,
                    response=applied.stored,
                )
            )
            self._store.record(
                "decision_recorded",
                now,
                epoch=self._epoch.value,
                subject=decision.decision_id,
                detail={
                    "operation": decision.operation.value,
                    "verdict": decision.verdict.value,
                    "state": applied.state,
                    "decided_by": decision.decided_by,
                    "key_fingerprint": checked.fingerprint,
                },
            )
        return applied

    def _apply(self, verified: VerifiedDecision, now: datetime) -> _Applied:
        decision = verified.decision
        match decision.operation:
            case DecisionOperation.ENGAGEMENT_CREATE:
                return self._apply_engagement_create(decision, now)
            case DecisionOperation.ENGAGEMENT_CLOSE:
                return self._apply_engagement_close(decision, now)
            case DecisionOperation.CREDENTIAL_ROTATE:
                return self._apply_credential_rotate(decision, now)
            case DecisionOperation.SELECT_EXISTING:
                return self._apply_select(decision, now)
            case DecisionOperation.CREATE:
                return self._apply_create(decision, now)
            case DecisionOperation.CREATE_AND_SELECT | DecisionOperation.SWITCH:
                return self._apply_request(decision, now)
            case DecisionOperation.CANCEL_DEFERRED:
                return self._apply_cancel(decision, now)
            case DecisionOperation.EXTEND_DEADLINE:
                return self._apply_extend(decision, now)
            case DecisionOperation.RECOVER_RESOLVE:
                return self._apply_resolve(decision, now)
        raise AuthorityError(
            ErrorCode.DECISION_UNSUPPORTED,
            f"A {decision.operation} decision is not applied by this host service yet.",
        )

    def _apply_engagement_create(self, decision: OperatorDecision, now: datetime) -> _Applied:
        spec = decision.engagement
        if spec is None:
            raise AuthorityError(ErrorCode.DECISION_INVALID, "The document has no engagement.")
        if self._store.open_engagement() is not None:
            raise AuthorityError(ErrorCode.ENGAGEMENT_EXISTS, "An engagement is already open.")
        if self._store.engagement(decision.engagement_id) is not None:
            raise AuthorityError(
                ErrorCode.DECISION_INVALID, "The document's engagement id was already used."
            )
        credential_id = new_id()
        secret = new_credential()
        engagement = Engagement(
            engagement_id=decision.engagement_id,
            mode=spec.mode,
            codex_thread_id=spec.codex_thread_id,
            workdir=spec.workdir,
            label=spec.label,
            coordinator_credential_id=credential_id,
            credential_generation=1,
            created_at=now,
            created_by_decision_id=decision.decision_id,
        )
        self._store.insert_engagement(engagement)
        self._store.insert_credential(
            credential_id, engagement.engagement_id, 1, secret, decision.decision_id, now
        )
        self._store.record(
            "engagement_created",
            now,
            epoch=self._epoch.value,
            subject=engagement.engagement_id,
            detail={
                "mode": engagement.mode.value,
                "codex_thread_id": engagement.codex_thread_id,
                "decision_id": decision.decision_id,
            },
        )
        stored = _decision_answer(decision, "applied")
        stored["engagement"] = engagement.to_dict()
        stored["credential"] = {"credential_id": credential_id, "generation": 1}
        return _Applied(_with_secret(stored, secret), stored, "applied", key_changed=True)

    def _apply_engagement_close(self, decision: OperatorDecision, now: datetime) -> _Applied:
        engagement = self._require_engagement(decision.engagement_id)
        eid = engagement.engagement_id
        transition = self._store.open_transition(eid)
        closed_transitions = []
        if transition is not None:
            if transition.event is not TransitionEvent.DECISION_VERIFIED:
                raise AuthorityError(
                    ErrorCode.TRANSITION_PENDING,
                    f"Transition {transition.transition_id} is under way; abort it or let it "
                    "finish before the engagement is closed.",
                )
            self._close_transition(
                transition, TransitionClosure.CANCELLED, now, "engagement_closed"
            )
            closed_transitions.append(transition.transition_id)
        closed_tasks = []
        for task in self._store.open_tasks(eid):
            if task.dispatch_state.is_dispatched:
                raise AuthorityError(
                    ErrorCode.SERVER_BUSY,
                    f"Task {task.task_id} is running; the engagement closes once it settles.",
                    reason="working",
                )
            self._close_before_dispatch(
                task, ErrorCode.AUTHORITY_REVOKED, "the engagement was closed", now
            )
            closed_tasks.append(task.task_id)
        request = self._store.open_request(eid)
        if request is not None:
            self._close_request(request, RequestState.CANCELLED, now, "engagement_closed")
        closed = engagement.closed(now, decision.decision_id)
        self._store.update_engagement(closed)
        self._store.revoke_credentials(eid, now)
        self._store.record(
            "engagement_closed",
            now,
            epoch=self._epoch.value,
            subject=eid,
            detail={
                "decision_id": decision.decision_id,
                "closed_tasks": closed_tasks,
                "closed_transitions": closed_transitions,
            },
        )
        stored = _decision_answer(decision, "applied")
        stored["engagement"] = closed.to_dict()
        stored["closed_tasks"] = closed_tasks
        stored["closed_transitions"] = closed_transitions
        return _Applied(stored, stored, "applied", key_changed=True)

    def _apply_credential_rotate(self, decision: OperatorDecision, now: datetime) -> _Applied:
        engagement = self._require_engagement(decision.engagement_id)
        eid = engagement.engagement_id
        credential_id = new_id()
        secret = new_credential()
        rotated = engagement.rotated(credential_id)
        self._store.revoke_credentials(eid, now)
        self._store.insert_credential(
            credential_id,
            eid,
            rotated.credential_generation,
            secret,
            decision.decision_id,
            now,
        )
        self._store.update_engagement(rotated)
        self._store.record(
            "credential_rotated",
            now,
            epoch=self._epoch.value,
            subject=eid,
            detail={
                "decision_id": decision.decision_id,
                "generation": rotated.credential_generation,
            },
        )
        stored = _decision_answer(decision, "applied")
        stored["credential"] = {
            "credential_id": credential_id,
            "generation": rotated.credential_generation,
        }
        return _Applied(_with_secret(stored, secret), stored, "applied", key_changed=True)

    def _apply_select(self, decision: OperatorDecision, now: datetime) -> _Applied:
        """Event 1 of an operator-initiated selection: the decision is consumed and the
        transition recorded at ``decision_verified``; the selection does not change here."""
        target = decision.target
        first_task = decision.first_task
        transition_id = decision.transition_id
        if target is None or first_task is None or transition_id is None:
            raise AuthorityError(ErrorCode.DECISION_INVALID, "The document names no target.")
        engagement = self._require_engagement(decision.engagement_id)
        eid = engagement.engagement_id
        self._require_quiet(engagement)
        self._require_headless(engagement)
        if self._store.transition(transition_id) is not None or self._store.is_retired(
            transition_id
        ):
            raise AuthorityError(
                ErrorCode.DECISION_INVALID, f"Transition id {transition_id} was already used."
            )
        if self._store.task(first_task.task_id) is not None:
            raise AuthorityError(
                ErrorCode.TASK_ID_CONFLICT,
                f"Task id {first_task.task_id} was already used.",
                task_id=first_task.task_id,
            )
        selection = self._store.current_selection(eid)
        transition = SelectionTransition(
            transition_id=transition_id,
            engagement_id=eid,
            kind=self._selection_kind(eid, selection, target.session_id),
            decision_id=decision.decision_id,
            request_id=None,
            from_session_id=None if selection is None else selection.session_id,
            from_revision=0 if selection is None else selection.revision,
            to_session_id=target.session_id,
            fresh=False,
            first_task_id=first_task.task_id,
            event=TransitionEvent.DECISION_VERIFIED,
            created_at=now,
            updated_at=now,
        )
        self._record_transition(
            transition,
            {
                "decision_id": decision.decision_id,
                "execution_cutoff_at": format_time(first_task.execution_cutoff_at),
            },
        )
        self._store.record(
            "transition_verified",
            now,
            epoch=self._epoch.value,
            subject=transition_id,
            detail={
                "kind": transition.kind.value,
                "to_session_id": target.session_id,
                "first_task_id": first_task.task_id,
                "decision_id": decision.decision_id,
            },
        )
        stored = _decision_answer(decision, "verified")
        stored["transition"] = transition.to_dict()
        stored["first_task"] = first_task.to_dict()
        return _Applied(stored, stored, "verified")

    def _apply_create(self, decision: OperatorDecision, now: datetime) -> _Applied:
        """Event 1 of a ``create`` you initiated: the decision is consumed, the new session's
        id reserved and the transition recorded at ``decision_verified``; the selection does
        not change here."""
        target = decision.target
        first_task = decision.first_task
        transition_id = decision.transition_id
        if target is None or first_task is None or transition_id is None or not target.fresh:
            raise AuthorityError(ErrorCode.DECISION_INVALID, "The document names no new session.")
        engagement = self._require_engagement(decision.engagement_id)
        eid = engagement.engagement_id
        self._require_quiet(engagement)
        self._require_headless(engagement)
        if self._store.transition(transition_id) is not None or self._store.is_retired(
            transition_id
        ):
            raise AuthorityError(
                ErrorCode.DECISION_INVALID, f"Transition id {transition_id} was already used."
            )
        if self._store.task(first_task.task_id) is not None:
            raise AuthorityError(
                ErrorCode.TASK_ID_CONFLICT,
                f"Task id {first_task.task_id} was already used.",
                task_id=first_task.task_id,
            )
        session_id = target.session_id
        if self._store.session(session_id) is not None or self._store.is_retired(session_id):
            raise AuthorityError(
                ErrorCode.DECISION_INVALID, f"Session id {session_id} was already used."
            )
        selection = self._store.current_selection(eid)
        self._store.put_session(
            ClaudeSession(
                session_id,
                eid,
                SessionOrigin.CREATED,
                decision.purpose or DEFAULT_PURPOSE,
                SessionState.RESERVED,
                now,
            )
        )
        transition = SelectionTransition(
            transition_id=transition_id,
            engagement_id=eid,
            kind=TransitionKind.INITIAL_CREATE if selection is None else TransitionKind.CREATE,
            decision_id=decision.decision_id,
            request_id=None,
            from_session_id=None if selection is None else selection.session_id,
            from_revision=0 if selection is None else selection.revision,
            to_session_id=session_id,
            fresh=True,
            first_task_id=first_task.task_id,
            event=TransitionEvent.DECISION_VERIFIED,
            created_at=now,
            updated_at=now,
        )
        self._record_transition(
            transition,
            {
                "decision_id": decision.decision_id,
                "execution_cutoff_at": format_time(first_task.execution_cutoff_at),
            },
        )
        self._store.record(
            "session_reserved",
            now,
            epoch=self._epoch.value,
            subject=session_id,
            detail={"transition_id": transition_id, "decision_id": decision.decision_id},
        )
        self._store.record(
            "transition_verified",
            now,
            epoch=self._epoch.value,
            subject=transition_id,
            detail={
                "kind": transition.kind.value,
                "to_session_id": session_id,
                "first_task_id": first_task.task_id,
                "decision_id": decision.decision_id,
            },
        )
        stored = _decision_answer(decision, "verified")
        stored["transition"] = transition.to_dict()
        stored["first_task"] = first_task.to_dict()
        return _Applied(stored, stored, "verified")

    def _apply_request(self, decision: OperatorDecision, now: datetime) -> _Applied:
        """Your answer to a Codex request (section 8.3). A denial closes it; an approval is
        consumed as event 1: the transition is recorded at ``decision_verified`` with the
        request's first task and your cutoff and waits (section 8.4), a create's reserved id its
        target; the selection does not change here."""
        request = None if decision.request_id is None else self._store.request(decision.request_id)
        if request is None or request.state is not RequestState.PENDING:
            raise AuthorityError(
                ErrorCode.REQUEST_NOT_PENDING, f"Request {decision.request_id} is not pending."
            )
        if now >= request.request_expires_at:
            raise AuthorityError(
                ErrorCode.REQUEST_NOT_PENDING,
                f"Request {request.request_id} expired at "
                f"{format_time(request.request_expires_at)}.",
            )
        if decision.verdict is DecisionVerdict.DENY:
            denied = self._close_request(
                request,
                RequestState.DENIED,
                now,
                "denied",
                closure=TransitionClosure.DENIED,
                decision_id=decision.decision_id,
            )
            stored = _decision_answer(decision, "denied")
            stored["request"] = denied.summary()
            return _Applied(stored, stored, "denied")
        target = decision.target
        first_task = decision.first_task
        transition_id = decision.transition_id
        if target is None or first_task is None or transition_id is None:
            raise AuthorityError(ErrorCode.DECISION_INVALID, "The document names no target.")
        engagement = self._require_engagement(decision.engagement_id)
        eid = engagement.engagement_id
        if self._open_holds(eid):
            raise AuthorityError(ErrorCode.SELECTION_HELD, "A hold is open; resolve it first.")
        waiting = self._store.open_transition(eid)
        if waiting is not None:
            raise AuthorityError(
                ErrorCode.TRANSITION_PENDING,
                f"Transition {waiting.transition_id} is open ({waiting.event}).",
            )
        self._require_headless(engagement)
        if self._store.transition(transition_id) is not None or self._store.is_retired(
            transition_id
        ):
            raise AuthorityError(
                ErrorCode.DECISION_INVALID, f"Transition id {transition_id} was already used."
            )
        if self._store.task(first_task.task_id) is not None:
            raise AuthorityError(
                ErrorCode.TASK_ID_CONFLICT,
                f"Task id {first_task.task_id} was already used.",
                task_id=first_task.task_id,
            )
        selection = self._store.current_selection(eid)
        if target.fresh:
            reserved = self._store.session(target.session_id)
            if (
                reserved is None
                or reserved.engagement_id != eid
                or reserved.state is not SessionState.RESERVED
            ):
                raise AuthorityError(
                    ErrorCode.DECISION_INVALID,
                    f"Session id {target.session_id} is not reserved for this request.",
                )
            kind = TransitionKind.INITIAL_CREATE if selection is None else TransitionKind.CREATE
        else:
            self._require_switch_target(target.session_id, eid, selection)
            kind = self._selection_kind(eid, selection, target.session_id)
        transition = SelectionTransition(
            transition_id=transition_id,
            engagement_id=eid,
            kind=kind,
            decision_id=decision.decision_id,
            request_id=request.request_id,
            from_session_id=None if selection is None else selection.session_id,
            from_revision=0 if selection is None else selection.revision,
            to_session_id=target.session_id,
            fresh=target.fresh,
            first_task_id=first_task.task_id,
            event=TransitionEvent.DECISION_VERIFIED,
            created_at=now,
            updated_at=now,
        )
        self._record_transition(
            transition,
            {
                "decision_id": decision.decision_id,
                "request_id": request.request_id,
                "execution_cutoff_at": format_time(first_task.execution_cutoff_at),
            },
        )
        approved = request.with_state(
            RequestState.APPROVED, decision_id=decision.decision_id, transition_id=transition_id
        )
        self._store.put_request(approved)
        self._store.record(
            "request_approved",
            now,
            epoch=self._epoch.value,
            subject=request.request_id,
            detail={"decision_id": decision.decision_id, "transition_id": transition_id},
        )
        self._store.record(
            "transition_verified",
            now,
            epoch=self._epoch.value,
            subject=transition_id,
            detail={
                "kind": transition.kind.value,
                "to_session_id": target.session_id,
                "first_task_id": first_task.task_id,
                "decision_id": decision.decision_id,
                "request_id": request.request_id,
            },
        )
        stored = _decision_answer(decision, "verified")
        stored["transition"] = transition.to_dict()
        stored["first_task"] = first_task.to_dict()
        stored["request"] = approved.summary()
        return _Applied(stored, stored, "verified")

    def _apply_cancel(self, decision: OperatorDecision, now: datetime) -> _Applied:
        """``cancel_deferred`` (section 8.4 step 2): the approved transition closes
        ``cancelled`` with its request while it waits for the authority to end A; after that
        the drain stands."""
        closed = self._cancel_waiting(decision, now)
        stored = _decision_answer(decision, "cancelled")
        stored["transition"] = closed.to_dict()
        request = None if closed.request_id is None else self._store.request(closed.request_id)
        if request is not None:
            stored["request"] = request.summary()
        return _Applied(stored, stored, "cancelled")

    def _apply_resolve(self, decision: OperatorDecision, now: datetime) -> _Applied:
        """``recover_resolve`` (section 8.4 step 8): an ``activation_uncertain`` hold resolved
        ``discard``. The previous selection is kept and X closes ``discarded``, its
        delivery staying ``unknown``; a fresh target's id is retired, an existing one kept; the
        hold is released by this decision. The launcher then retires the attempt's dispatch,
        an existing target's additions quarantined (D31)."""
        closed = self._discard_uncertain(decision, now)
        stored = _decision_answer(decision, "discarded")
        stored["hold_id"] = decision.hold_id
        stored["transition"] = closed.to_dict()
        return _Applied(stored, stored, "discarded")

    # --- extensions (section 6.6, D30) ---------------------------------------------------------

    def _extension_refusal(
        self, task: TaskRecord, spec: ExtensionSpec | None, now: datetime
    ) -> tuple[str, datetime]:
        """Section 6.6's refusals, in its order, raised: the task running, the dispatch and
        the deadline you saw its current ones, that deadline not passed by the host's clock
        (synchronized, or "passed" means nothing), and no other extension of the task still
        unknown. Returns the task's dispatch id and deadline."""
        dispatch_id = task.dispatch_id
        deadline = task.deadline_at
        if (
            task.is_settled
            or task.dispatch_state not in EXTENSION_RUNNING
            or dispatch_id is None
            or deadline is None
        ):
            raise AuthorityError(
                ErrorCode.STALE_DECISION,
                f"Task {task.task_id} is not running (it is {task.dispatch_state.value}); "
                "nothing was extended.",
                task_id=task.task_id,
                reason="task_not_running",
            )
        if spec is not None and spec.dispatch_id != dispatch_id:
            raise AuthorityError(
                ErrorCode.STALE_DECISION,
                f"The extension names dispatch {spec.dispatch_id}, not the task's {dispatch_id}.",
                task_id=task.task_id,
                reason="dispatch_mismatch",
            )
        if spec is not None and spec.deadline_seen != deadline:
            raise AuthorityError(
                ErrorCode.STALE_DECISION,
                f"The deadline you saw, {format_time(spec.deadline_seen)}, is not the task's "
                f"current one, {format_time(deadline)}; nothing was extended.",
                task_id=task.task_id,
                reason="stale_deadline",
            )
        if not self._synchronized():
            raise AuthorityError(
                ErrorCode.TIME_BOUND_UNAVAILABLE,
                "The host's clock is not synchronized, so it cannot tell whether the deadline "
                "passed; nothing was extended.",
                task_id=task.task_id,
            )
        if now >= deadline:
            raise AuthorityError(
                ErrorCode.DEADLINE_PASSED,
                f"The deadline {format_time(deadline)} has passed by the host's clock; nothing "
                "was extended.",
                task_id=task.task_id,
            )
        for row in self._store.extensions_of(task.task_id):
            if row.outcome == ExtensionOutcome.SENT.value:
                raise AuthorityError(
                    ErrorCode.EXTENSION_PENDING,
                    f"Extension {row.decision_id} of the task is still unknown; one at a time.",
                    task_id=task.task_id,
                )
        return dispatch_id, deadline

    def _apply_extend(self, decision: OperatorDecision, now: datetime) -> _Applied:
        """``extend_deadline`` by section 6.6's rules: recorded ``sent`` on the task and in its
        own row, in the decision's transaction. The follower, started once the lock is
        released, carries it to the launcher's one outcome; nothing here moves a deadline."""
        spec = decision.extension
        if spec is None:
            raise AuthorityError(ErrorCode.DECISION_INVALID, "The document carries no extension.")
        task = self.task(spec.task_id)
        if task.engagement_id != decision.engagement_id:
            raise AuthorityError(
                ErrorCode.DECISION_MISMATCH,
                f"The document's engagement is not task {task.task_id}'s.",
                task_id=task.task_id,
            )
        dispatch_id, _ = self._extension_refusal(task, spec, now)
        extension = DeadlineExtension(
            decision_id=decision.decision_id,
            deadline_seen=spec.deadline_seen,
            new_deadline=spec.new_deadline,
            outcome=ExtensionOutcome.SENT,
            recorded_at=now,
        )
        self._store.put_task(
            task.with_changes(deadline_extensions=(*task.deadline_extensions, extension))
        )
        self._store.put_extension(
            ExtensionRow(
                decision_id=decision.decision_id,
                task_id=task.task_id,
                dispatch_id=dispatch_id,
                outcome=ExtensionOutcome.SENT.value,
                recorded_at=now,
                document={
                    "epoch": self._epoch.value,
                    "old_deadline": format_time(spec.deadline_seen),
                    "new_deadline": format_time(spec.new_deadline),
                    "sent": False,
                    "sent_at": None,
                    "commands": [],
                    "launcher": None,
                    "relay": {},
                    "reason": None,
                    "decided_at": None,
                },
            )
        )
        self._store.record(
            "extension_recorded",
            now,
            epoch=self._epoch.value,
            subject=task.task_id,
            detail={
                "decision_id": decision.decision_id,
                "dispatch_id": dispatch_id,
                "old_deadline": format_time(spec.deadline_seen),
                "new_deadline": format_time(spec.new_deadline),
            },
        )
        stored = _decision_answer(decision, ExtensionOutcome.SENT.value)
        stored["task_id"] = task.task_id
        stored["extension"] = extension.to_dict()
        return _Applied(stored, stored, ExtensionOutcome.SENT.value)

    def resume_transitions(self) -> None:
        """Section 6.6 at a host start: the transitions (the coordinator's), then every
        extension still ``sent``. One never sent is refused by the host (``superseded``: its
        decision belongs to an earlier epoch, which sends nothing more); one sent is followed
        by its decision id, the launcher's record deciding."""
        super().resume_transitions()
        for row in self._store.extensions_in(ExtensionOutcome.SENT.value):
            if row.document.get("sent"):
                self._begin_extension(row.decision_id)
            else:
                self._finish_extension(
                    row.decision_id, ExtensionOutcome.REFUSED, "superseded", None
                )

    def _begin_extension(self, decision_id: str) -> None:
        """Carry an extension to its outcome on a thread of its own, kept with the dispatchers
        (so :meth:`close` waits for it)."""
        with self._dispatch_lock:
            if self._closing.is_set() or decision_id in self._dispatchers:
                return
            thread = threading.Thread(
                target=self._extension_thread,
                args=(decision_id,),
                name=f"orbital-host-extension-{decision_id[:8]}",
                daemon=True,
            )
            self._dispatchers[decision_id] = thread
        thread.start()

    def _extension_thread(self, decision_id: str) -> None:
        try:
            self._carry_extension(decision_id)
        except StoppingError:
            LOG.info("extensions stopped; extension %s stays as recorded", decision_id)
        except StorageUnavailableError as exc:
            LOG.warning("the store failed while extension %s was carried: %s", decision_id, exc)
        except Exception:
            LOG.exception("extension %s failed", decision_id)
        finally:
            with self._dispatch_lock:
                self._dispatchers.pop(decision_id, None)

    def _carry_extension(self, decision_id: str) -> None:
        """Section 6.6 at the host. ``set_deadline`` goes to the launcher only while it holds
        this epoch's lease, recorded sent before the first copy leaves; never sent by the time
        the host's clock passes the old deadline, the extension is ``refused`` by the host
        itself (``not_sent``). Once sent, the prepare is relayed over the executor link, and
        the launcher's record, asked by the decision id, decides the one outcome: a copy it
        never received is sent again, also past the old deadline, where the launcher's fence
        refuses and records it. Nothing the host does raises the deadline. An ``applied``
        commit is relayed until the exec service answers."""
        row = self._store.extension(decision_id)
        if row is None or row.outcome != ExtensionOutcome.SENT.value:
            return
        old = parse_time(str(row.document.get("old_deadline")), "old_deadline")
        payload = {
            "dispatch_id": row.dispatch_id,
            "decision_id": decision_id,
            "old_deadline": str(row.document.get("old_deadline")),
            "new_deadline": str(row.document.get("new_deadline")),
        }
        launcher = self._launcher
        command: LauncherCommand | None = None
        if not row.document.get("sent"):
            while not (launcher.up and self._leased()):
                if self._now() >= old:
                    self._finish_extension(decision_id, ExtensionOutcome.REFUSED, "not_sent", None)
                    return
                self._sleep(DISPATCH_POLL_SECONDS)
            if self._now() >= old:
                self._finish_extension(decision_id, ExtensionOutcome.REFUSED, "not_sent", None)
                return
            self._extension_sent(decision_id)
            command = self._send_extension(decision_id, payload, None)
            self._relay_extension(
                decision_id,
                ExecutorCommandKind.DEADLINE_PREPARE,
                payload,
                lambda: False,
                PREPARE_RELAY_SECONDS,
            )
        while True:
            self._check_closing()
            current = self._store.extension(decision_id)
            if current is None or current.outcome != ExtensionOutcome.SENT.value:
                return
            try:
                found = launcher.extension(decision_id)
            except LinkError:
                self._sleep(DISPATCH_POLL_SECONDS)
                continue
            state = found.get("state")
            found_document = found.get("document")
            document = found_document if isinstance(found_document, dict) else None
            outcome = EXTENSION_FINAL.get(str(state))
            if outcome is not None:
                reason = None if document is None else document.get("reason")
                self._finish_extension(
                    decision_id, outcome, None if reason is None else str(reason), document
                )
                if outcome is ExtensionOutcome.APPLIED:
                    self._relay_extension(
                        decision_id,
                        ExecutorCommandKind.DEADLINE_COMMIT,
                        payload,
                        lambda: self._require_task(row.task_id).is_settled,
                        None,
                    )
                return
            if state == "not_received" and launcher.up and self._leased():
                command = self._send_extension(decision_id, payload, command)
            self._sleep(DISPATCH_POLL_SECONDS)

    def _extension_sent(self, decision_id: str) -> None:
        """Recorded before the first copy leaves: from now on only the launcher's record can
        state the outcome."""
        now = self._now()
        with self._lock:
            row = self._store.extension(decision_id)
            if row is None or row.document.get("sent"):
                return
            with self._store.transaction():
                self._store.put_extension(
                    replace(
                        row, document={**row.document, "sent": True, "sent_at": format_time(now)}
                    )
                )
                self._store.record(
                    "extension_sent",
                    now,
                    epoch=self._epoch.value,
                    subject=row.task_id,
                    detail={"decision_id": decision_id, "dispatch_id": row.dispatch_id},
                )

    def _send_extension(
        self, decision_id: str, payload: dict[str, Any], command: LauncherCommand | None
    ) -> LauncherCommand | None:
        """``set_deadline``: the same command again while the launcher never received it,
        otherwise a new one (the first, or after an earlier epoch's copy was not applied);
        the launcher answers a known decision id from its record."""
        launcher = self._launcher
        if command is not None:
            try:
                status = launcher.command_status(command.command_id)
            except LinkError:
                return command
            if status is None:
                launcher.resend(command)
                return command
            if status.state is ReceiptState.REFUSED:
                # Refused before any record of the extension (its payload): final.
                self._finish_extension(
                    decision_id, ExtensionOutcome.REFUSED, status.reason or "refused", None
                )
                return command
            if status.state is not ReceiptState.NOT_APPLIED:
                return command
        try:
            sent, _ = launcher.send(LauncherCommandKind.SET_DEADLINE, payload)
        except LinkError:
            return command
        with self._lock:
            row = self._store.extension(decision_id)
            if row is not None:
                commands = [*row.document.get("commands", []), sent.command_id]
                with self._store.transaction():
                    self._store.put_extension(
                        replace(row, document={**row.document, "commands": commands})
                    )
        return sent

    def _relay_extension(
        self,
        decision_id: str,
        kind: ExecutorCommandKind,
        payload: dict[str, Any],
        stop: Callable[[], bool],
        budget_seconds: float | None,
    ) -> None:
        """The host's copy of an extension message over the executor link (section 6.6), one
        command asked for by its id until the exec service answers, *stop* says so or the
        budget passes. Its answer is a fact kept in the extension's row; it never authorizes
        anything (a late commit revives nothing there)."""
        executor = self._executor
        until = None if budget_seconds is None else time.monotonic() + budget_seconds
        command = None
        receipt = None
        while True:
            if command is None:
                try:
                    command, receipt = executor.send(kind, payload)
                except LinkError:
                    command = None
            elif receipt is None or not receipt.state.is_final:
                try:
                    found = executor.command_status(command.command_id)
                except LinkError:
                    found = None
                else:
                    receipt = executor.resend(command) if found is None else found
            if receipt is not None and receipt.state.is_final:
                break
            if (until is not None and time.monotonic() > until) or stop():
                break
            self._sleep(DISPATCH_POLL_SECONDS)
        answer = (
            None
            if receipt is None or not receipt.state.is_final
            else {
                "state": receipt.state.value,
                "reason": receipt.reason,
                "detail": receipt.detail,
            }
        )
        now = self._now()
        with self._lock:
            row = self._store.extension(decision_id)
            if row is None:
                return
            relay = dict(row.document.get("relay") or {})
            relay[kind.value] = {
                "command_id": None if command is None else command.command_id,
                "answer": answer,
                "at": format_time(now),
            }
            with self._store.transaction():
                self._store.put_extension(replace(row, document={**row.document, "relay": relay}))
                self._store.record(
                    "extension_relayed",
                    now,
                    epoch=self._epoch.value,
                    subject=row.task_id,
                    detail={
                        "decision_id": decision_id,
                        "kind": kind.value,
                        "answered": answer is not None,
                        "state": None if answer is None else answer["state"],
                        "reason": None if answer is None else answer["reason"],
                    },
                )

    def _finish_extension(
        self,
        decision_id: str,
        outcome: ExtensionOutcome,
        reason: str | None,
        launcher_document: dict[str, Any] | None,
    ) -> None:
        """The one outcome: on the extension's row, on the task's extension with the deadline
        the launcher enforces, and, applied, the task's ``deadline_at`` moved; the decision's
        recorded state follows."""
        now = self._now()
        with self._lock:
            row = self._store.extension(decision_id)
            if row is None or row.outcome != ExtensionOutcome.SENT.value:
                return
            task = self._require_task(row.task_id)
            old = parse_time(str(row.document.get("old_deadline")), "old_deadline")
            new = parse_time(str(row.document.get("new_deadline")), "new_deadline")
            applied = outcome is ExtensionOutcome.APPLIED
            refusal = (reason or "refused") if outcome is ExtensionOutcome.REFUSED else None
            extensions = tuple(
                replace(
                    item,
                    outcome=outcome,
                    reason=refusal,
                    launcher_deadline=new if applied else old,
                )
                if item.decision_id == decision_id
                else item
                for item in task.deadline_extensions
            )
            changes: dict[str, Any] = {"deadline_extensions": extensions}
            if applied:
                changes["deadline_at"] = new
            with self._store.transaction():
                self._store.put_task(task.with_changes(**changes))
                self._store.put_extension(
                    replace(
                        row,
                        outcome=outcome.value,
                        document={
                            **row.document,
                            "launcher": launcher_document,
                            "reason": reason,
                            "decided_at": format_time(now),
                        },
                    )
                )
                self._store.set_decision_state(decision_id, outcome.value)
                self._store.record(
                    f"extension_{outcome.value}",
                    now,
                    epoch=self._epoch.value,
                    subject=row.task_id,
                    detail={
                        "decision_id": decision_id,
                        "dispatch_id": row.dispatch_id,
                        "reason": reason,
                        "deadline_at": format_time(new if applied else old),
                    },
                )

    def _extension_outcome(self, task_id: str) -> tuple[ExtensionRow, str | None] | None:
        """The task's last extension and its outcome as the launcher's record states it now
        (``None`` while it cannot be read): the host's row, or the launcher asked by the
        decision id while the row says ``sent``."""
        rows = self._store.extensions_of(task_id)
        if not rows:
            return None
        last = rows[-1]
        if last.outcome != ExtensionOutcome.SENT.value:
            return last, last.outcome
        try:
            found = self._launcher.extension(last.decision_id)
        except LinkError:
            return last, None
        state = str(found.get("state"))
        return last, state if state in EXTENSION_FINAL else None

    # --- the deadline as the host shows it (section 6.6) ------------------------------------

    def deadline_document(self, task_id: str) -> dict[str, Any]:
        """``GET /v2/tasks/<id>/deadline`` on the operator socket (an added read): the canonical
        deadline as the host records it, the text section 6.6 shows for it, each extension with
        the host's account of it, and each endpoint's enforcement."""
        with self._lock:
            task = self.task(task_id)
            rows = self._store.extensions_of(task_id)
            now = self._now()
        pending = next(
            (row for row in reversed(rows) if row.outcome == ExtensionOutcome.SENT.value), None
        )
        deadline = task.deadline_at
        if pending is not None:
            old = str(pending.document.get("old_deadline"))
            new = str(pending.document.get("new_deadline"))
            if pending.document.get("sent"):
                text = (
                    f"extension sent, outcome unknown: the deadline is {old}, or {new} if the "
                    f"launcher committed it before {old}; the worker side enforces {new} only "
                    "if it held the commit notice by then"
                )
            else:
                text = f"extension recorded, not yet sent: the deadline is {old}"
        elif task.is_settled:
            text = f"settled {task.status.value}"
        elif deadline is None:
            text = "no deadline yet: the dispatch is not committed"
        elif now >= deadline:
            text = "deadline reached (enforced by the launcher), outcome pending"
        else:
            text = f"running; the deadline is {format_time(deadline)}"
        recorded = {item.decision_id: item for item in task.deadline_extensions}
        extensions = []
        for row in rows:
            item = recorded.get(row.decision_id)
            extensions.append(
                {
                    "decision_id": row.decision_id,
                    "outcome": row.outcome,
                    "reason": row.document.get("reason"),
                    "old_deadline": row.document.get("old_deadline"),
                    "new_deadline": row.document.get("new_deadline"),
                    "sent": bool(row.document.get("sent")),
                    "recorded_at": format_time(row.recorded_at),
                    "decided_at": row.document.get("decided_at"),
                    "relay": row.document.get("relay") or {},
                    "facts": None if item is None else item.to_dict(),
                }
            )
        return {
            "task_id": task.task_id,
            "dispatch_id": task.dispatch_id,
            "status": task.status.value,
            "deadline_at": optional_time(deadline),
            "text": text,
            "extensions": extensions,
            "enforcement": {
                name: value.to_dict() for name, value in sorted(task.enforcement.items())
            },
        }

    def instrument_evidence(self, task_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
        """``POST /v2/tasks/<id>/instrument-evidence`` on the operator socket (an added route):
        what an instrument outside the processes timestamped against the host's clock for one
        endpoint (section 6.6: the write counter and the fake upstream in the fixtures, the
        recording relay in Phase F). A project write or a new submission after the endpoint's
        enforced deadline is a ``cutoff_breach`` (it outranks a late freeze); a response after
        it to a request made before it is ``upstream_unknown``, kept in the evidence only."""
        instrument = body.get("instrument")
        endpoint = body.get("endpoint")
        observations = body.get("observations")
        if not isinstance(instrument, str) or not instrument.strip():
            raise AuthorityError(ErrorCode.INVALID_REQUEST, "instrument must name the instrument.")
        if endpoint not in ("launcher", "worker"):
            raise AuthorityError(ErrorCode.INVALID_REQUEST, "endpoint must be launcher or worker.")
        if not isinstance(observations, list) or not observations:
            raise AuthorityError(ErrorCode.INVALID_REQUEST, "observations must be a list.")
        parsed = [_observation(item) for item in observations]
        now = self._now()
        with self._lock:
            task = self.task(task_id)
            current = task.enforcement.get(str(endpoint))
            deadline = (
                current.deadline_at
                if current is not None and current.deadline_at is not None
                else task.deadline_at
            )
            if deadline is None:
                raise AuthorityError(
                    ErrorCode.INVALID_REQUEST,
                    "The task has no deadline yet.",
                    task_id=task_id,
                )
            breaches = [
                item
                for item in parsed
                if item["effect"] in BREACH_EFFECTS and item["at"] > deadline
            ]
            unknown = [
                item
                for item in parsed
                if item["effect"] == "response"
                and item["at"] > deadline
                and item["request_at"] is not None
                and item["request_at"] <= deadline
            ]
            report = {
                "instrument": instrument,
                "deadline_at": format_time(deadline),
                "observations": len(parsed),
                "cutoff_breach": [_shown(item, deadline) for item in breaches],
                "upstream_unknown": [_shown(item, deadline) for item in unknown],
            }
            reports = [*_evidence_reports(current), report]
            evidence = canonical_json({"reports": reports}).decode("utf-8")
            base = current or EndpointEnforcement(deadline_at=deadline)
            breached = base.state is EnforcementState.CUTOFF_BREACH
            if breaches or breached:
                latenesses = [to_unix_ns(item["at"]) - to_unix_ns(deadline) for item in breaches]
                effects = {str(item["effect"]) for item in breaches}
                if breached:
                    latenesses.append(base.lateness_ns or 0)
                    effects |= set((base.cause or "").split(",")) - {""}
                updated = replace(
                    base,
                    state=EnforcementState.CUTOFF_BREACH,
                    lateness_ns=max(latenesses),
                    cause=",".join(sorted(effects)),
                    evidence=evidence,
                )
            else:
                updated = replace(base, evidence=evidence)
            enforcement = {**task.enforcement, str(endpoint): updated}
            with self._store.transaction():
                self._store.put_task(task.with_changes(enforcement=enforcement))
                self._store.record(
                    "instrument_evidence",
                    now,
                    epoch=self._epoch.value,
                    subject=task_id,
                    detail={
                        "endpoint": endpoint,
                        "instrument": instrument,
                        "cutoff_breach": len(breaches),
                        "upstream_unknown": len(unknown),
                    },
                )
        return {"task_id": task_id, "endpoint": endpoint, "enforcement": updated.to_dict()}

    def _refresh_enforcement(self, run: DispatchRun) -> None:
        """Each endpoint's enforcement of the deadline and each extension's facts, from the two
        record streams (section 6.6): the deadline each side enforced, its points with their
        bounds [L, U], a late freeze with its lateness and cause, and its exit. An endpoint
        that never acted on a deadline has none; instrument evidence already on the task stays
        (a breach outranks a late freeze). Unreadable records change nothing."""
        dispatch_id = run.dispatch_id
        launcher_records = _pages(
            lambda after: self._launcher.state(
                dispatch_id=dispatch_id, after=after, limit=RECORD_PAGE
            )
        )
        executor_records = _pages(
            lambda after: self._executor.state(
                dispatch_id=dispatch_id, after=after, limit=RECORD_PAGE
            )
        )
        try:
            launcher_found = self._launcher.dispatch(dispatch_id)
        except LinkError:
            launcher_found = None
        try:
            executor_found = self._executor.dispatch(dispatch_id)
        except LinkError:
            executor_found = None
        launcher_document = (
            launcher_found.get("document") if isinstance(launcher_found, dict) else None
        )
        with self._lock:
            task = self._require_task(run.task_id)
            enforcement = dict(task.enforcement)
            launcher_deadline = _launcher_deadline(launcher_document, run.grant.deadline_at)
            worker_deadline = _worker_deadline(executor_found)
            built = {
                "launcher": None
                if launcher_records is None
                else _endpoint_enforcement(
                    launcher_records,
                    launcher_deadline,
                    LAUNCHER_DEADLINE_CAUSES,
                    "launcher",
                ),
                "worker": None
                if executor_records is None or worker_deadline is None
                else _endpoint_enforcement(
                    executor_records, worker_deadline, WORKER_DEADLINE_CAUSES, "worker"
                ),
            }
            for name, value in built.items():
                if value is not None:
                    enforcement[name] = _merged_enforcement(value, enforcement.get(name))
            extensions = tuple(
                _extension_facts(item, launcher_document, executor_found)
                for item in task.deadline_extensions
            )
            if enforcement == dict(task.enforcement) and extensions == task.deadline_extensions:
                return
            with self._store.transaction():
                self._store.put_task(
                    task.with_changes(enforcement=enforcement, deadline_extensions=extensions)
                )

    def _selection_kind(
        self, engagement_id: str, selection: SelectionRow | None, session_id: str
    ) -> TransitionKind:
        if selection is None:
            return TransitionKind.INITIAL_SELECT
        known = self._store.session(session_id)
        if known is None or known.engagement_id != engagement_id:
            return TransitionKind.ADOPT
        earlier = self._store.selections(engagement_id, 0, selection.revision)
        if any(row.session_id == session_id for row in earlier):
            return TransitionKind.RETURN
        return TransitionKind.SWITCH

    def _record_refusal(self, raw: bytes, code: ErrorCode) -> None:
        """Note a refused decision in the timeline: its id if it has one, and the code."""
        try:
            subject: str | None = peek_decision_id(raw)
        except DecisionRefusedError:
            subject = None
        try:
            with self._store.transaction():
                self._store.record(
                    "decision_refused",
                    self._now(),
                    epoch=self._epoch.value,
                    subject=subject,
                    detail={"code": code.value},
                )
        except Exception:  # the refusal is answered even if it cannot be noted
            LOG.exception("could not record a refused decision")

    # --- transitions and holds -------------------------------------------------------------

    def _close_transition(
        self,
        transition: SelectionTransition,
        closure: TransitionClosure,
        now: datetime,
        reason: str,
        *,
        retire_target: bool = True,
        **changes: Any,
    ) -> SelectionTransition:
        """Close an open transition with *closure* and *changes* (its delivery, its processes).
        It is retired; its existing target keeps its id, and a fresh target's id is retired
        with it (D31) unless *retire_target* is false: a superseded request keeps its reserved
        id for the document that answers it again. Call it in a transaction."""
        closed = transition.advanced(TransitionEvent.CLOSED, now, closure=closure, **changes)
        self._store.update_transition(closed, {"reason": reason})
        self._store.set_decision_state(transition.decision_id, closure.value)
        self._store.retire(transition.transition_id, "transition", reason, now)
        if transition.fresh and retire_target:
            self._store.retire(transition.to_session_id, "session", reason, now)
            reserved = self._store.session(transition.to_session_id)
            if reserved is not None and reserved.state is SessionState.RESERVED:
                self._store.put_session(reserved.with_state(SessionState.RETIRED))
        if self._store.task(transition.first_task_id) is None:
            # R2 (section 6.6): the first task's reservation, recorded at event 1, ends with X.
            self._capacity.release(transition.first_task_id, now, TRANSITION_CLOSED)
        self._store.record(
            "transition_closed",
            now,
            epoch=self._epoch.value,
            subject=transition.transition_id,
            detail={"closure": closure.value, "reason": reason},
        )
        return closed

    def _close_before_dispatch(
        self, task: TaskRecord, code: ErrorCode, message: str, now: datetime
    ) -> TaskRecord:
        closed = task.with_changes(
            status=code.category,
            error=ErrorDetail(code, message),
            dispatch_state=DispatchState.CLOSED,
            settled_at=now,
            deferred=None,
        )
        self._store.put_task(closed)
        self._store.clear_task_prompt(task.task_id)
        if code is ErrorCode.STALE_SELECTION:
            # R2 section 13 (K11): the brief's digest, kept 24 hours from the closure.
            self._store.put_refusal_receipt(
                RefusalReceiptRow(task.task_id, "task", task.prompt_sha256, code.value, now),
                expired_before=now - RECEIPT_KEEP,
            )
        self._store.record(
            "task_closed",
            now,
            epoch=self._epoch.value,
            subject=task.task_id,
            detail={"code": code.value, "dispatch_state": task.dispatch_state.value},
        )
        self._prune(now)
        return closed

    def open_hold(
        self,
        kind: HoldKind,
        detail: str,
        *,
        engagement_id: str | None = None,
        task_id: str | None = None,
        transition_id: str | None = None,
        session_id: str | None = None,
    ) -> RecoveryHold:
        """Open a hold; every hold stops new work on the selection until it is released."""
        with self._lock:
            now = self._now()
            hold = RecoveryHold(
                hold_id=new_id(),
                kind=kind,
                opened_at=now,
                detail=detail,
                engagement_id=engagement_id,
                task_id=task_id,
                transition_id=transition_id,
                session_id=session_id,
            )
            with self._store.transaction():
                self._store.put_hold(hold)
                self._store.record(
                    "hold_opened",
                    now,
                    epoch=self._epoch.value,
                    subject=hold.hold_id,
                    detail={"kind": kind.value, "engagement_id": engagement_id},
                )
            return hold

    # --- dispatch (sections 8.1 steps 2 and 3, 8.2; trace 5.5) ---------------------------------

    def close(self, timeout: float = 10.0) -> None:
        """Stop dispatching: every dispatcher ends at its next step, and a dispatch it carried
        stays as recorded, for the next start to reconcile (section 8.6). A read waiting on a
        task's events returns what it has (R2 section 7.1)."""
        self._closing.set()
        with self._dispatch_lock:
            threads = list(self._dispatchers.values())
        for thread in threads:
            if thread is not threading.current_thread():
                thread.join(timeout)
        self._events.close()

    def _begin_dispatch(self, task_id: str) -> None:
        """Carry a task taken in from its capacity step to its slot's release, on a thread of
        its own: the host's lock is never held while it waits on another component."""
        with self._dispatch_lock:
            if self._closing.is_set() or task_id in self._dispatchers:
                return
            thread = threading.Thread(
                target=self._dispatch,
                args=(task_id,),
                name=f"orbital-host-dispatch-{task_id[:8]}",
                daemon=True,
            )
            self._dispatchers[task_id] = thread
        thread.start()

    def _dispatch(self, task_id: str) -> None:
        try:
            self._carry(task_id)
        except StoppingError:
            LOG.info("dispatching stopped; task %s stays as recorded", task_id)
        except HeldError:
            LOG.warning("task %s is held; its dispatch waits for reconciliation", task_id)
        except StorageUnavailableError as exc:
            LOG.warning("the store failed while task %s was dispatched: %s", task_id, exc)
        except Exception:
            LOG.exception("the dispatch of task %s failed", task_id)
        finally:
            with self._dispatch_lock:
                self._dispatchers.pop(task_id, None)

    def _carry(self, task_id: str) -> None:
        task = self._store.task(task_id)
        if task is None or task.dispatch_state not in WAITING_STATES:
            return
        self.capacity_step(task)  # R2's capacity, outside the lock (section 8.1 step 2)
        run = self._commit(task_id)
        if run is None:
            return
        if self._announce(run) and self._open(run) and self._start(run):
            self._settle(run, self._follow(run))
        self._close_both(run)
        self._await_termination(run)

    def _commit(self, task_id: str) -> DispatchRun | None:
        """Section 8.1 step 3: revalidate from the stored authorization, then record the
        dispatch id with ``deadline_at`` and take the slot, in one transaction under the
        lock. A failed revalidation closes the task before dispatch with its reason; a busy
        slot or an open transition keeps it waiting (``deferred``).

        R2 (section 6.6, D18): so does report capacity. The host's reservation is taken last,
        in a transaction of its own (step 2), once nothing else holds the task back, and a
        release wakes the wait. With it held, the task stays deferred (``store_physical``, D20)
        while the store, measured at each pass, is above its physical limit or its volume below
        the free-space floor. A reporting task then asks the executor's grant for it, outside
        the lock (section 7.2), and stays deferred (``outbox_capacity``) while the executor's
        outbox has no room. A task deferred for capacity longer than
        ``ORBITAL_DEFERRED_TASK_MAX_SECONDS`` since its intake closes ``not_started``
        (``report_capacity``). A task that waits for the slot or a transition again is no
        longer deferred for capacity: its record's deferral ends. After any restart nothing
        is committed until the executor's grants are reconciled by their ids (``reconcile``,
        :meth:`reconcile_grants`), outside the lock; a reconciliation the executor does not
        answer counts as the executor unreachable."""
        links_until = time.monotonic() + LINK_WAIT_SECONDS
        deferred = False
        while True:
            self._check_closing()
            seen = self._capacity.version
            with self._lock:
                task = self._store.task(task_id)
                if task is None or task.dispatch_state not in WAITING_STATES:
                    return None
                now = self._now()
                refusal = self._revalidate(task)
                if refusal is not None:
                    with self._store.transaction():
                        self._close_before_dispatch(task, refusal[0], refusal[1], now)
                    return None
                if self._deferral_expired(task, now):
                    with self._store.transaction():
                        self._close_deferred(task, now)
                    return None
                wait = self._commit_wait(task)
                if wait == "capacity" and self._take_capacity(task, now):
                    links_until = time.monotonic() + LINK_WAIT_SECONDS
                    continue  # held: the commitment's other items are checked again at once
                if wait == "store":
                    with self._store.transaction():
                        self._defer(task, DeferralReason.STORE_PHYSICAL, (), now)
                if wait is None:
                    return self._record_commitment(task, now)
                link = "executor" if wait == "reconcile" else wait
                if link in {"launcher", "executor"} and time.monotonic() > links_until:
                    with self._store.transaction():
                        self._close_before_dispatch(
                            task,
                            ErrorCode.NOT_STARTED,
                            f"The {link} became unreachable before the dispatch was opened "
                            f"({link}_unreachable); nothing was started.",
                            now,
                        )
                    return None
                if wait in {"slot", "transition"} and (not deferred or task.deferred is not None):
                    with self._store.transaction():
                        # R1a's wait, recorded once; R2: no longer a deferral for capacity.
                        self._store.put_task(
                            task.with_changes(dispatch_state=DispatchState.DEFERRED, deferred=None)
                        )
                        if not deferred:
                            self._store.record(
                                "task_deferred",
                                now,
                                epoch=self._epoch.value,
                                subject=task_id,
                                detail={"waiting_for": wait},
                            )
                    deferred = True
            if wait == "grant":
                self._grant_step(task, seen)  # outside the lock: the executor is asked
                links_until = time.monotonic() + LINK_WAIT_SECONDS
            elif wait == "reconcile":
                if self.reconcile_grants():  # outside the lock: the executor is asked
                    links_until = time.monotonic() + LINK_WAIT_SECONDS
                else:
                    self._sleep(DISPATCH_POLL_SECONDS)
            elif wait in {"capacity", "store"}:
                self._capacity.wait(seen, DISPATCH_POLL_SECONDS)
                links_until = time.monotonic() + LINK_WAIT_SECONDS
            else:
                self._sleep(DISPATCH_POLL_SECONDS)

    def _synchronized(self) -> bool:
        """Whether the host's clock reports itself synchronized. An unsynchronized clock
        issues no cutoff and starts nothing (section 6.6, UT-TIME): its readings bound no
        component's time."""
        return self._launcher.clock.read().synchronized

    def _require_synchronized(self) -> None:
        """Refuse a decision's cutoff on an unsynchronized clock."""
        if not self._synchronized():
            raise AuthorityError(
                ErrorCode.TIME_BOUND_UNAVAILABLE,
                "The host's clock is not synchronized, so it issues no cutoff; nothing was issued.",
            )

    def _revalidate(self, task: TaskRecord) -> tuple[ErrorCode, str] | None:
        """The stored authorization still holds (section 8.1 step 3): the engagement open, the
        coordinator credential not rotated since intake, no hold, the selection current, no
        refusal for the engagement's execution mode (R3 section 5.4,
        :meth:`_interactive_refusal`); and the host's clock synchronized, without which no
        deadline is enforced. The drain hold of the engagement's open transition is not one
        (:meth:`_holding`): the task waits for that transition's outcome (:meth:`_commit_wait`)."""
        engagement = self._store.open_engagement()
        if engagement is None or engagement.engagement_id != task.engagement_id:
            return ErrorCode.AUTHORITY_REVOKED, "The task's engagement is no longer open."
        if task.credential_generation != engagement.credential_generation:
            return (
                ErrorCode.AUTHORITY_REVOKED,
                "The coordinator credential was rotated after the task was taken in.",
            )
        if self._holding(engagement.engagement_id):
            return ErrorCode.SELECTION_HELD, "A hold is open; the task was not dispatched."
        selection = self._store.current_selection(engagement.engagement_id)
        current = None if selection is None else (selection.session_id, selection.revision)
        if current != (task.claude_session_id, task.selection_revision):
            return (
                ErrorCode.STALE_SELECTION,
                f"The task targets session {task.claude_session_id} at revision "
                f"{task.selection_revision}; the selection changed before its dispatch.",
            )
        interactive = self._interactive_refusal(engagement.engagement_id)
        if interactive is not None:
            return interactive, _interactive_message(interactive, "the task was not dispatched")
        if not self._synchronized():
            return (
                ErrorCode.TIME_BOUND_UNAVAILABLE,
                "The host's clock is not synchronized, so no deadline can be enforced "
                "(time_bound_unavailable); nothing was started.",
            )
        return None

    def _holding(self, engagement_id: str) -> list[RecoveryHold]:
        """The open holds that close a task waiting for its commitment: every open hold of the
        engagement but the drain hold of its open transition (D33). That hold is the
        transition's own, and section 8.1 step 3 keeps a task whose slot is reserved for a
        transition waiting until that transition's outcome, after which a committed change
        makes it ``stale_selection``. A drain hold of any other transition, or one left open
        once its transition has closed, still closes the task ``selection_held``."""
        transition = self._store.open_transition(engagement_id)
        return [
            hold
            for hold in self._open_holds(engagement_id)
            if transition is None
            or hold.kind is not HoldKind.DRAIN_PENDING
            or hold.transition_id != transition.transition_id
        ]

    def _commit_wait(self, task: TaskRecord) -> str | None:
        """What the commitment still waits for: the slot, a transition's outcome, a link; after
        a restart, the executor's grants reconciled by their ids (``reconcile``, R2 section
        6.6); then report capacity, last, so that a task waiting for anything else takes no
        capacity meanwhile: the host's reservation, the store as measured now (``store``, D20),
        then, for a reporting task, the executor's grant for it (``grant``, section 7.2)."""
        if self._slot is not None and self._slot != task.task_id:
            return "slot"
        if self._store.open_transition(task.engagement_id) is not None:
            return "transition"
        if not self._launcher.up:
            return "launcher"
        if not self._executor.up:
            return "executor"
        if not self._grants_reconciled():
            return "reconcile"
        row = self._capacity.reservation(task.task_id)
        if row is None or not row.is_held:
            return "capacity"
        if not self._store_admits():
            return "store"
        grant = GrantState(row.grant_state)
        if self._reports(task) and grant in (GrantState.NONE, GrantState.REQUESTED):
            return "grant"
        return None

    # --- R2: capacity (section 6.6, D18) -----------------------------------------------------

    def _take_capacity(self, task: TaskRecord, now: datetime) -> bool:
        """Under the lock, step 2's host reservation for *task*: held, in a transaction of its
        own, once the check passes (``True``). Until then the task stays deferred, its record
        following the tasks it waits on."""
        with self._store.transaction():
            if self._capacity.reservation(task.task_id) is None:
                # Taken in before the ledger kept reservations.
                self._capacity.open(task.task_id, task.engagement_id, now, held=False)
            check = self._capacity.hold(task.task_id, now)
            if check is None or check.fits:
                return True
            self._defer(task, DeferralReason.REPORT_CAPACITY, check.holders, now)
        return False

    def _defer(
        self, task: TaskRecord, reason: DeferralReason, waiting_on: tuple[str, ...], now: datetime
    ) -> None:
        """In the caller's transaction, keep *task* deferred for capacity (*reason*), waiting on
        the tasks *waiting_on*: its record's deferral follows them, ``since`` kept from when the
        deferral began, and the timeline records it whenever its reason changes."""
        noted = task.deferred
        deferral = TaskDeferral(reason, waiting_on, now if noted is None else noted.since)
        if deferral != noted or task.dispatch_state is not DispatchState.DEFERRED:
            self._store.put_task(
                task.with_changes(dispatch_state=DispatchState.DEFERRED, deferred=deferral)
            )
        self._note_deferral(task.task_id, noted, deferral, now)

    def _note_deferral(
        self, task_id: str, noted: TaskDeferral | None, deferral: TaskDeferral, now: datetime
    ) -> None:
        """The timeline's record of a task deferred for capacity, beside R1a's ``slot`` and
        ``transition``: once when its deferral begins and again whenever its reason changes
        (its ``task_deferred`` events follow its record)."""
        if noted is not None and noted.reason is deferral.reason:
            return
        self._store.record(
            "task_deferred",
            now,
            epoch=self._epoch.value,
            subject=task_id,
            detail={"waiting_for": deferral.reason.value, "waiting_on": list(deferral.waiting_on)},
        )

    def _deferral_expired(self, task: TaskRecord, now: datetime) -> bool:
        """Whether *task*, an ordinary task deferred for capacity, was taken in at least
        ``ORBITAL_DEFERRED_TASK_MAX_SECONDS`` ago (by the host's clock). An approved first task
        waits under its signed cutoff instead."""
        return (
            task.deferred is not None
            and task.origin is not TaskOrigin.TRANSITION
            and (now - task.accepted_at).total_seconds() >= self._deferred_max
        )

    def _close_deferred(self, task: TaskRecord, now: datetime) -> None:
        """Close an expired deferral ``not_started`` (``report_capacity``), in a transaction:
        the closure releases its reservation. Resubmitting it is a new action."""
        self._close_before_dispatch(
            task,
            ErrorCode.NOT_STARTED,
            f"The task waited {self._deferred_max} s for report capacity without a dispatch "
            "(report_capacity); nothing was started. Resubmitting it is a new action.",
            now,
        )

    def expire_deferrals(self) -> int:
        """R2 section 6.6, the host's sweep: close each ordinary task deferred for capacity
        longer than ``ORBITAL_DEFERRED_TASK_MAX_SECONDS`` since its intake, whether or not its
        dispatch thread still runs. How many it closed."""
        closed = 0
        with self._lock:
            now = self._now()
            for task in self._store.deferred_tasks():
                if self._deferral_expired(task, now):
                    with self._store.transaction():
                        self._close_deferred(task, now)
                    closed += 1
        return closed

    # --- R2: the physical store (section 6.6, D20) -------------------------------------------

    def _store_admits(self) -> bool:
        """At an admission check: whether the store, measured now, admits a task (its files
        within the physical limit, its volume above the free-space floor). Always, without a
        meter."""
        return self._meter is None or self._meter.admits()

    def _at_floor(self) -> bool:
        """Whether the store's volume was last measured below its free-space floor: the host
        then writes only settlement, receipts and lifecycle events. Never, without a meter."""
        return self._meter is not None and self._meter.at_floor()

    def checkpoint_store(self) -> None:
        """R2 section 6.6 (D20), on the reports thread every ``CHECKPOINT_SECONDS``: a passive
        checkpoint of the store, which never waits for a reader, then its measurement. The
        first measurement of an episode below the free-space floor records
        ``store_reader_pinned`` with the processes other than the host that hold the store's
        files open, for the operator to end the reader that keeps the log from restarting.
        The checkpoint is attempted throughout: once that reader ends, the log restarts from
        its start and admissions resume."""
        meter = self._meter
        if meter is None:
            return
        found = meter.checkpoint()
        if not meter.pinned_due(found):
            return
        holders = self._store.holders()
        with self._lock:
            now = self._now()
            with self._store.transaction():
                self._store.record(
                    STORE_READER_PINNED,
                    now,
                    epoch=self._epoch.value,
                    detail={
                        "volume_free_bytes": found.volume_free_bytes,
                        "free_space_min_bytes": meter.floor,
                        "used_bytes": found.used,
                        "wal_bytes": found.wal_bytes,
                        "holders": holders,
                    },
                )
        meter.note_pinned(now, holders)
        LOG.warning(
            "the host store's volume has %s bytes free, below its floor of %d bytes: only "
            "settlement, receipts and lifecycle events are written; processes holding the "
            "store's files open: %s",
            found.volume_free_bytes,
            meter.floor,
            ", ".join(f"{item['pid']} ({item['command'] or '?'})" for item in holders)
            or "none found",
        )

    # --- R2: the executor's grant (sections 6.6 and 7.2) ------------------------------------

    def _reports(self, task: TaskRecord) -> bool:
        """Whether *task*'s dispatch reports (R2 section 7.2): its launcher reports a worker
        skill, so its grant carries R2's keys, and its reports are on. Only such a dispatch
        gets a capability and a stream, so only it needs the executor's grant."""
        return self._launcher.worker_skill is not None and task.worker_reports_enabled

    def _grant_step(self, task: TaskRecord, seen: int) -> None:
        """Outside the lock, the commitment's ``grant`` wait (sections 6.6 and 7.2): the
        executor's grant asked for (:meth:`_obtain_grant`). Granted, or the task closed
        meanwhile: the commitment is checked again at once. An outbox without room keeps the
        task deferred (``outbox_capacity``), waiting on the tasks whose grants the outbox
        holds, until the ledger changes or :data:`GRANT_POLL_SECONDS` pass. A grant that cannot
        be had closes the task ``not_started``; anything else waits a poll. *seen* is the
        ledger's version before the pass."""
        step, reason = self._obtain_grant(task.task_id, task.engagement_id)
        if step is GrantStep.GRANTED:
            return
        if step is GrantStep.RETRY:
            self._sleep(DISPATCH_POLL_SECONDS)
            return
        with self._lock:
            current = self._store.task(task.task_id)
            if current is None or current.dispatch_state not in WAITING_STATES:
                return
            now = self._now()
            with self._store.transaction():
                if step is GrantStep.FAILED:
                    self._close_before_dispatch(
                        current,
                        ErrorCode.NOT_STARTED,
                        "The executor did not grant the task's report capacity reservation "
                        f"({reason}); nothing was started.",
                        now,
                    )
                    return
                holders = self._capacity.grant_holders(task.task_id)
                self._defer(current, DeferralReason.OUTBOX_CAPACITY, holders, now)
        self._capacity.wait(seen, GRANT_POLL_SECONDS)

    def _obtain_grant(self, task_id: str, engagement_id: str) -> tuple[GrantStep, str | None]:
        """Outside the lock, R2 sections 6.6 and 7.2: ask the executor's grant for *task_id*'s
        held reservation (``reserve_capacity``, by the reservation's id) and settle its row by
        the answer (:meth:`_settle_grant`); an approved first task's grant is asked for the
        same way, before its record exists. While the last refusal said the outbox had no
        room, and no answer since has stated room enough, the reservation is only read by its
        id, which records nothing and states the outbox's free capacity again. The step, and
        for ``failed`` its reason."""
        executor = self._executor
        try:
            executor.prepare()
        except LinkError:
            return GrantStep.RETRY, None
        with self._lock:
            row = self._capacity.reservation(task_id)
            if row is None or not row.is_held:
                return GrantStep.RETRY, None
            if GrantState(row.grant_state) is GrantState.GRANTED:
                return GrantStep.GRANTED, None
        if self._outbox_short(row):
            try:
                executor.reservation(row.reservation_id)
            except LinkError as exc:
                LOG.info("the executor's outbox could not be read again: %s", exc)
                return GrantStep.OUTBOX, None
            if self._outbox_short(row):
                return GrantStep.OUTBOX, None
        with self._lock:
            try:
                with self._store.transaction():
                    sent = self._capacity.request(
                        task_id, engagement_id, self._epoch.value, self._now()
                    )
                    if sent is None:
                        return GrantStep.RETRY, None
                    command = executor.record(ExecutorCommandKind.RESERVE_CAPACITY, sent.to_dict())
            except LinkError:
                return GrantStep.RETRY, None
        try:
            receipt = self._deliver(
                lambda: (command, executor.resend(command)),
                executor.resend,
                executor.command_status,
                COMMAND_BUDGET_SECONDS,
            )
        except LinkError as exc:
            LOG.warning("the executor's answer for reservation %s: %s", sent.reservation_id, exc)
            return GrantStep.FAILED, "invalid_answer"
        return self._settle_grant(sent, command.epoch, receipt)

    def _outbox_short(self, row: ReservationRow) -> bool:
        """Whether the executor's outbox is known to have no room for *row*'s grant: its last
        request was refused ``outbox_capacity``, and the free capacity the executor has stated
        since, in its current epoch, is still below what it needed."""
        refused = row.document.get("grant_refused")
        needed = refused.get("needed") if isinstance(refused, Mapping) else None
        reading = self._executor.outbox
        facts = self._executor.facts
        if not isinstance(needed, int) or reading is None or reading.free is None:
            return False
        return facts is not None and reading.epoch == facts.epoch and reading.free < needed

    def _settle_grant(
        self, sent: CapacityReservation, epoch: str, receipt: CommandReceipt | None
    ) -> tuple[GrantStep, str | None]:
        """Settle the row of the reservation *sent* by the executor's answer to
        ``reserve_capacity``, recorded under the executor's *epoch* (sections 6.6 and 7.2):

        * granted: the grant is the task's to use, unless its row closed meanwhile (released
          or renewed), whose grant stays to be cancelled;
        * ``outbox_capacity``: refused, the outbox's sizes kept, so it is asked for again once
          the executor states room for it;
        * no longer obtainable by its id (cancelled, in conflict, or already bound or released
          at the executor): a new reservation takes the row's place (:data:`GRANT_RENEWED`),
          to be asked for at the next pass;
        * not applied (recorded under an earlier executor epoch): asked for again;
        * refused otherwise (``invalid_payload``), not answered within the command's budget,
          or answered with something that is not an answer: ``failed``. A row the executor
          may hold a grant of stays ``requested``, so that the task's closure, which releases
          it, has that grant cancelled.
        """
        if receipt is None:
            return GrantStep.FAILED, "executor_unreachable"
        if not receipt.state.is_final:
            return GrantStep.FAILED, _reason(receipt)
        with self._lock:
            now = self._now()
            try:
                answer = self._executor.reservation_answer(receipt, sent)
            except LinkError as exc:
                LOG.warning("%s", exc)
                return GrantStep.FAILED, "invalid_answer"
            state = receipt.state
            with self._store.transaction():
                if state is ReceiptState.APPLIED and answer.state is ReservationState.GRANTED:
                    if self._capacity.granted(sent.reservation_id, epoch, now):
                        return GrantStep.GRANTED, None
                    return GrantStep.RETRY, None
                if answer.needed is not None:
                    self._capacity.refused(
                        sent.reservation_id, answer.outbox_free, answer.needed, now
                    )
                    return GrantStep.OUTBOX, None
                if answer.reservation is not None:
                    row = self._capacity.reservation(sent.task_id)
                    if row is not None and row.reservation_id == sent.reservation_id:
                        LOG.warning(
                            "the executor answered reservation %s %s (%s); a new reservation "
                            "takes its place",
                            sent.reservation_id,
                            _reason(receipt),
                            answer.reservation.state.value,
                        )
                        self._capacity.renew(sent.task_id, now, GRANT_RENEWED)
                    return GrantStep.RETRY, None
                if state is ReceiptState.NOT_APPLIED:
                    # Recorded under an earlier executor epoch: nothing was stored.
                    self._capacity.refused(sent.reservation_id, None, None, now)
                    return GrantStep.RETRY, None
                if state is ReceiptState.REFUSED:
                    # The executor stored nothing, and no later request would change that.
                    self._capacity.refused(sent.reservation_id, None, None, now)
                return GrantStep.FAILED, _reason(receipt)

    def reconcile_grants(self) -> bool:
        """R2 section 6.6, "Reservations across failures": after any restart, the host's (this
        start) or the executor's (a new epoch in its hello), every executor reservation the
        host has not settled is reconciled by its id before anything is dispatched. Each one
        asked for or granted is read by its id and settled (:meth:`_reconcile_grant`); then
        every grant to cancel is cancelled until the executor answers
        (:meth:`_send_cancellations`), so that a grant no dispatch bound before the restart is
        never used. Outside the lock, one pass at a time, never beside the cancel sender's; the
        reports thread runs it, and so do a commitment and an approved first task waiting for
        it. Whether the executor's grants are reconciled under its current epoch: ``False``
        while the executor cannot be asked, or a cancellation is not answered yet."""
        with self._lock:
            if self._grants_reconciled():
                return True
        executor = self._executor
        with self._grants_lock:
            with self._lock:
                if self._grants_reconciled():
                    return True  # reconciled by another pass meanwhile
            if not executor.up:
                return False
            try:
                facts = executor.prepare()
            except LinkError:
                return False
            with self._lock:
                rows = [
                    row
                    for row in self._capacity.unresolved()
                    if GrantState(row.grant_state) is not GrantState.CANCELLING
                ]
            for row in rows:
                try:
                    found = executor.reservation(row.reservation_id)
                except LinkError as exc:
                    LOG.info("the executor's grants are reconciled later: %s", exc)
                    return False
                with self._lock, self._store.transaction():
                    self._reconcile_grant(row.reservation_id, found, facts.epoch)
            self._send_cancellations()
            with self._lock:
                current = executor.facts
                if current is None or current.epoch != facts.epoch:
                    return False  # the executor restarted meanwhile: reconciled again
                if self._capacity.cancellations():
                    return False
                self._grants_epoch = facts.epoch
        LOG.info(
            "the executor's grants are reconciled (%d read by their ids) under its epoch %s",
            len(rows),
            facts.epoch,
        )
        return True

    def _grants_reconciled(self) -> bool:
        """Under the lock, R2 section 6.6: whether anything may be dispatched, the executor
        grants the host had not settled having been reconciled by their ids under the
        executor's current epoch (:meth:`reconcile_grants`). With none unsettled there is
        nothing to reconcile, and the epoch counts as reconciled."""
        facts = self._executor.facts
        epoch = None if facts is None else facts.epoch
        if epoch is not None and epoch == self._grants_epoch:
            return True
        if self._capacity.unresolved():
            return False
        self._grants_epoch = epoch
        return True

    def _grants_view(self) -> dict[str, Any]:
        """Under the lock, for the operator's view (:meth:`executor_document`): how many
        executor grants the host has not settled, by state, and whether they are reconciled,
        judged as :meth:`_grants_reconciled` judges it, without recording the epoch."""
        rows = self._capacity.unresolved()
        view: dict[str, Any] = dict.fromkeys(UNRESOLVED, 0)
        for row in rows:
            view[row.grant_state] += 1
        facts = self._executor.facts
        epoch = None if facts is None else facts.epoch
        view["reconciled"] = not rows or (epoch is not None and epoch == self._grants_epoch)
        return view

    def _reconcile_grant(
        self, reservation_id: str, found: ExecutorReservation | None, executor_epoch: str
    ) -> None:
        """Under the lock, in the caller's transaction (:meth:`reconcile_grants`): settle one
        row asked for or granted by the executor's row, read by its id (*found*; ``None`` when
        the executor holds none). Bound to a dispatch that opened (``bound`` or ``released``
        there), the grant stays bound. Asked for under this authorization epoch, it is granted
        when the executor holds it with the fields asked for, and asked for again by its id
        when the executor holds none (a request it never received, or a restored store).
        Otherwise it is not the row's to use: in conflict, cancelled, unreadable, or of an
        earlier authorization epoch, which a restart leaves unused. The row is then renewed
        (:data:`GRANT_RENEWED`), its grant to be cancelled, and a task that still waits asks
        for the new one."""
        row = self._store.reservation(reservation_id)
        if row is None or GrantState(row.grant_state) not in (
            GrantState.REQUESTED,
            GrantState.GRANTED,
        ):
            return  # settled meanwhile
        now = self._now()
        if found is not None and found.state in (
            ReservationState.BOUND,
            ReservationState.RELEASED,
        ):
            self._capacity.reconciled(reservation_id, GrantState.BOUND, executor_epoch, now)
            return
        try:
            sent: CapacityReservation | None = grant_reservation(row)
        except ValueError:
            sent = None
        if sent is not None and sent.authority_epoch == self._epoch.value:
            if found is None:
                self._capacity.reconciled(reservation_id, GrantState.NONE, executor_epoch, now)
                return
            if found.state is ReservationState.GRANTED and found.reservation == sent:
                self._capacity.reconciled(reservation_id, GrantState.GRANTED, executor_epoch, now)
                return
        if sent is None:
            why = "its fields cannot be read"
        elif sent.authority_epoch != self._epoch.value:
            why = "asked for under an earlier authorization epoch"
        elif found is not None and found.reservation != sent:
            why = "the executor holds it with other fields"
        else:
            why = f"the executor holds it {'unknown' if found is None else found.state.value}"
        LOG.warning(
            "reservation %s cannot be used after the restart (%s); a new reservation takes its "
            "place, and its grant is cancelled",
            reservation_id,
            why,
        )
        self._capacity.renew(row.task_id, now, GRANT_RENEWED)

    def send_cancellations(self) -> int:
        """R2 section 6.6, the host's sweep (the reports thread): ``cancel_reservation`` for each
        executor grant to cancel (``cancelling``: its task or its dispatch attempt closed
        unused, or its row was renewed), oldest first, with the fields it was asked for, until
        the executor answers it. A cancellation recorded before is asked for by its command's
        id first, and the same command sent again only when the executor has no record of it
        under the epoch it was recorded with, where no record means never received; otherwise
        a new one is recorded, which changes nothing at the executor the second time.
        Settlement, Stop and reads never wait for it; after a restart nothing is dispatched
        until each is answered (:meth:`reconcile_grants`). The sweep waits while the link is
        down, and stops at the first cancellation the executor does not answer; one pass runs
        at a time. How many grants it settled."""
        with self._grants_lock:
            return self._send_cancellations()

    def _send_cancellations(self) -> int:
        """One pass of :meth:`send_cancellations`, its caller holding ``_grants_lock``."""
        executor = self._executor
        if not executor.up:
            return 0
        try:
            executor.prepare()
        except LinkError:
            return 0
        with self._lock:
            rows = self._capacity.cancellations()
        settled = 0
        for row in rows:
            if self._closing.is_set():
                break
            try:
                if self._cancel_grant(row):
                    settled += 1
            except LinkError as exc:
                LOG.info("the executor's grants are cancelled later: %s", exc)
                break
        return settled

    def _cancel_grant(self, row: ReservationRow) -> bool:
        """One grant's ``cancel_reservation`` (:meth:`send_cancellations`), recorded before it is
        sent; whether its answer settled the grant. Raises :class:`LinkError` when the executor
        did not answer."""
        executor = self._executor
        try:
            sent = grant_reservation(row)
        except ValueError as exc:
            # No cancellation can name fields the row does not keep.
            LOG.warning("%s; it is recorded cancelled", exc)
            with self._lock, self._store.transaction():
                self._capacity.cancel_answered(
                    row.reservation_id, GrantState.CANCELLED, self._now()
                )
            return True
        recorded = row.document.get("cancel_command_id")
        command: ExecutorCommand | None = None
        receipt: CommandReceipt | None = None
        if isinstance(recorded, str):
            receipt = executor.command_status(recorded)
            if receipt is None:
                command = self._cancel_to_resend(recorded)
                if command is None:
                    with self._lock, self._store.transaction():
                        self._capacity.note_cancel_command(row.reservation_id, None)
                    return False
        else:
            with self._lock, self._store.transaction():
                command = executor.record(ExecutorCommandKind.CANCEL_RESERVATION, sent.to_dict())
                self._capacity.note_cancel_command(row.reservation_id, command.command_id)
        if command is not None:
            receipt = executor.resend(command)
        if receipt is None:
            raise LinkError(
                f"the executor did not answer the cancellation of reservation {row.reservation_id}"
            )
        return receipt.state.is_final and self._settle_cancel(sent, receipt)

    def _cancel_to_resend(self, command_id: str) -> ExecutorCommand | None:
        """The recorded ``cancel_reservation`` *command_id*, of which the executor has no
        record, to send again (same id, same sequence): only under the executor's epoch it was
        recorded with, where no record means never received. ``None`` under another epoch, or
        for a record that cannot be read: a new command takes its place."""
        found = self._store.command(command_id)
        facts = self._executor.facts
        if found is None or facts is None or facts.epoch != found.receiver_epoch:
            return None
        try:
            return command_to_send(found.document)
        except ValueError as exc:
            LOG.warning("the cancellation %s cannot be sent again: %s", command_id, exc)
            return None

    def _settle_cancel(self, sent: CapacityReservation, receipt: CommandReceipt) -> bool:
        """Under the lock, the executor's answer to ``cancel_reservation`` for the reservation
        *sent* (section 6.6): cancelled; bound, which the executor keeps until it has delivered
        the task's stream, or released already; in conflict (the id stored with other fields)
        or refused otherwise (``invalid_payload``), where the executor holds no grant this row
        could cancel. Not applied (recorded under an earlier executor epoch): a new command is
        recorded at the next sweep. An answer that cannot be read is asked for again by its
        command's id. Whether the grant is settled."""
        with self._lock:
            now = self._now()
            try:
                answer = self._executor.reservation_answer(receipt, sent)
            except LinkError as exc:
                LOG.warning("%s; the cancellation is asked for again", exc)
                return False
            state = receipt.state
            if state is ReceiptState.APPLIED:
                released = answer.state is ReservationState.RELEASED
                settled = GrantState.BOUND if released else GrantState.CANCELLED
            elif state is ReceiptState.NOT_APPLIED:
                with self._store.transaction():
                    self._capacity.note_cancel_command(sent.reservation_id, None)
                return False
            elif receipt.reason == ReservationRefusal.RESERVATION_BOUND.value:
                settled = GrantState.BOUND
            else:
                LOG.warning(
                    "the executor answered the cancellation of reservation %s %s; it holds no "
                    "grant of it to cancel",
                    sent.reservation_id,
                    _reason(receipt),
                )
                settled = GrantState.CANCELLED
            with self._store.transaction():
                self._capacity.cancel_answered(sent.reservation_id, settled, now)
            return True

    def _record_transition(
        self, transition: SelectionTransition, detail: Mapping[str, Any]
    ) -> None:
        """Event 1's records of X, in its transaction: X at ``decision_verified`` and, R2
        (section 6.6), its first task's reservation, which your decision takes in. The tasks of
        the engagement waiting before their dispatch hand back the reservations they hold
        (see :mod:`orbital_core.host.report_capacity`)."""
        now = transition.created_at
        self._store.insert_transition(transition, detail)
        for task in self._store.tasks_waiting(transition.engagement_id):
            self._capacity.hand_back(task.task_id, now)
        self._capacity.open(transition.first_task_id, transition.engagement_id, now, held=False)
        self._first_capacity(transition, now)

    def _record_commitment(self, task: TaskRecord, now: datetime) -> DispatchRun | None:
        prompt = self._store.task_prompt(task.task_id)
        engagement = self._store.open_engagement()
        if prompt is None or engagement is None:
            with self._store.transaction():
                self._close_before_dispatch(
                    task, ErrorCode.NOT_STARTED, "The task's prompt is no longer kept.", now
                )
            return None
        data = encode_text(prompt)
        # R2 (section 7.2): the dispatch id is the reservation's dispatch attempt.
        dispatch_id, reservation_id = self._attempt(task.task_id)
        deadline = (now + timedelta(seconds=task.execution_timeout_seconds)).replace(microsecond=0)
        exec_token = secrets.token_urlsafe(TOKEN_BYTES)
        control_token = secrets.token_urlsafe(TOKEN_BYTES)
        grant = DispatchGrant(
            dispatch_id=dispatch_id,
            task_id=task.task_id,
            engagement_id=task.engagement_id,
            codex_thread_id=engagement.codex_thread_id,
            session_id=task.claude_session_id,
            fresh_session=False,
            selection_revision=task.selection_revision,
            prompt_sha256=task.prompt_sha256,
            prompt_bytes=len(data),
            deadline_at=deadline,
            exec_token_sha256=token_digest(exec_token),
            mode=LaunchMode.PRINT,
            **grant_skill_fields(
                self._launcher.worker_skill,
                self._store.active_worker_installation(task.engagement_id),
                task.worker_skill,
                worker_reports=task.worker_reports_enabled,
            ),
        )
        committed = task.with_changes(
            dispatch_state=DispatchState.COMMITTED,
            dispatch_id=dispatch_id,
            deadline_at=deadline,
            deferred=None,
        )
        with self._store.transaction():
            self._store.put_task(committed)
            self._store.record(
                "task_committed",
                now,
                epoch=self._epoch.value,
                subject=task.task_id,
                detail={"dispatch_id": dispatch_id, "deadline_at": format_time(deadline)},
            )
        self._slot = task.task_id
        run = DispatchRun(
            task.task_id,
            dispatch_id,
            grant,
            data,
            exec_token,
            control_token,
            exec_digest=grant.exec_token_sha256,
            control_digest=token_digest(control_token),
            reservation_id=reservation_id if grant.worker_reports is True else None,
        )
        self._live_tokens.note(run)  # R2 section 6.7: guarded while its task holds the slot
        return run

    def _announce(self, run: DispatchRun) -> bool:
        """``open_tools``: the executor learns the dispatch's token digests and deadline
        before the launcher hears of the dispatch (trace 5.5 step 3).

        A grant with the worker skill fields adds R2's five keys (R2 section 7.2), all five or
        none: whether the task's commands may report, the task's worker skill mode, the
        engagement's registered install id, the selection revision ``whoami`` answers with
        (section 7.3), and the executor reservation whose grant the dispatch uses (section
        6.6), named exactly when it reports. The executor issues the dispatch a capability
        only when ``worker_reports`` is true, binding the grant to it, which the host then
        records ``bound``. A grant without them is R1a's, and so is its command."""
        grant = run.grant
        payload: dict[str, Any] = {
            "dispatch_id": run.dispatch_id,
            "task_id": run.task_id,
            "session_id": grant.session_id,
            "exec_token_sha256": run.exec_digest,
            "control_token_sha256": run.control_digest,
            "deadline_at": format_time(grant.deadline_at),
        }
        if grant.worker_skill is not None:
            payload |= {
                "worker_reports": grant.worker_reports is True,
                "worker_skill": grant.worker_skill.value,
                "engagement_skill_install_id": grant.engagement_skill_install_id,
                "selection_revision": grant.selection_revision,
                "reservation_id": run.reservation_id,
            }
        executor = self._executor
        run.tools_maybe_open = True
        receipt = self._deliver(
            lambda: executor.send(ExecutorCommandKind.OPEN_TOOLS, payload),
            executor.resend,
            executor.command_status,
            COMMAND_BUDGET_SECONDS,
        )
        if receipt is not None and receipt.state is ReceiptState.APPLIED:
            if run.reservation_id is not None:
                # The executor bound the grant with the capability it issued the dispatch.
                with self._lock, self._store.transaction():
                    self._capacity.bound(run.reservation_id, self._now())
            self._note(run, "tools_opened", {})
            return True
        reason = "executor_unreachable" if receipt is None else _reason(receipt)
        if receipt is not None:
            run.tools_maybe_open = False
        if reason == "profile_violation":
            # The worker sandbox does not hold the profile (a foreign run, section 8.5): no
            # admission anywhere until you resolve it.
            self._hold_once(
                run,
                HoldKind.PROFILE_VIOLATION,
                "the executor refused new work: the worker profile does not hold",
            )
        self._not_started(
            run, ErrorCode.NOT_STARTED, f"The executor did not open the tools ({reason}).", reason
        )
        return False

    def _open(self, run: DispatchRun) -> bool:
        """``open_dispatch``: the launcher records the dispatch (section 8.2 step 1)."""
        launcher = self._launcher
        run.dispatch_maybe_open = True
        receipt = self._deliver(
            lambda: launcher.send(LauncherCommandKind.OPEN_DISPATCH, run.grant.to_dict()),
            launcher.resend,
            launcher.command_status,
            COMMAND_BUDGET_SECONDS,
        )
        if receipt is None or not receipt.state.is_final:
            # The launcher may hold the dispatch: reconciled by its id (section 8.6), the
            # slot kept until then.
            self.open_hold(
                HoldKind.DISPATCH_OPEN_UNKNOWN,
                f"the launcher's answer to opening dispatch {run.dispatch_id} was not obtained",
                engagement_id=run.grant.engagement_id,
                task_id=run.task_id,
                session_id=run.grant.session_id,
            )
            raise HeldError
        if receipt.state is ReceiptState.APPLIED:
            self._update_task(run, dispatch_state=DispatchState.OPENED)
            self._note(run, "dispatch_opened", {"deadline_at": format_time(run.grant.deadline_at)})
            if run.grant.is_activation:
                self._activation_opened(run)
            return True
        run.dispatch_maybe_open = False
        reason = _reason(receipt)
        run.refusal = reason
        self._not_started(
            run,
            ErrorCode.NOT_STARTED,
            f"The launcher did not open the dispatch ({reason}).",
            reason,
        )
        return False

    def _start(self, run: DispatchRun) -> bool:
        """``start``: the prompt and both tokens go to the launcher, and only there; the host
        forgets the tokens and its copy of the prompt once the launcher answered."""
        if run.prompt is None or run.exec_token is None or run.control_token is None:
            raise RuntimeError(f"dispatch {run.dispatch_id} was already handed over")
        payload = {
            "dispatch_id": run.dispatch_id,
            "prompt": encode_base64(run.prompt),
            "exec_token": run.exec_token,
            "control_token": run.control_token,
        }
        launcher = self._launcher
        run.process_possible = True
        left = (run.grant.deadline_at - self._now()).total_seconds()
        receipt = self._deliver(
            lambda: launcher.send(LauncherCommandKind.START, payload),
            launcher.resend,
            launcher.command_status,
            max(COMMAND_BUDGET_SECONDS, left + COMMAND_BUDGET_SECONDS),
        )
        run.prompt = run.exec_token = run.control_token = None
        with self._lock, self._store.transaction():
            self._store.clear_task_prompt(run.task_id)
        if receipt is not None and receipt.state is ReceiptState.APPLIED:
            self._update_task(run, dispatch_state=DispatchState.LAUNCHED)
            process = receipt.detail.get("process")
            self._note(run, "dispatch_started", {"process": process})
            return True
        if receipt is None or not receipt.state.is_final:
            # The process may run: its outcome comes from the launcher's record.
            run.start_unconfirmed = True
            self._note(run, "start_unconfirmed", {})
            return True
        run.process_possible = False
        reason = _reason(receipt)
        run.refusal = reason
        code = _start_failure(reason)
        self._not_started(run, code, f"The launcher did not start the task ({reason}).", reason)
        return False

    def _follow(self, run: DispatchRun) -> dict[str, Any] | None:
        """The launcher's record of the dispatch, until its process ended: the release, the
        admission, then the outcome (``GET /l1/dispatches/<id>``). Never inferred from
        silence: an unreachable launcher is asked again. A ``start`` whose answer was never
        obtained is settled from the record once the deadline passed (section 8.6): closed
        with no start recorded, the prompt never left. The outcome comes with the record's
        worker skill evidence beside it, under ``worker_skill`` (R2 section 8.1), which the
        outcome itself never carries. Its work closed at the deadline (``work_closed``) is
        published as ``deadline_reached`` (R2 section 6.1), before any outcome."""
        launcher = self._launcher
        ended = False
        while True:
            self._check_closing()
            try:
                answer = launcher.state(dispatch_id=run.dispatch_id, after=run.launcher_seq)
            except LinkError:
                self._sleep(DISPATCH_POLL_SECONDS)
                continue
            for record in answer.get("records") or []:
                if not isinstance(record, dict):
                    continue
                sequence = record.get("sequence")
                if isinstance(sequence, int) and sequence > run.launcher_seq:
                    run.launcher_seq = sequence
                kind = record.get("kind")
                found_detail = record.get("detail")
                detail: dict[str, Any] = found_detail if isinstance(found_detail, dict) else {}
                if kind == "prompt_released" and not run.running:
                    run.running = True
                    self._update_task(run, dispatch_state=DispatchState.RUNNING)
                    self._note(run, "task_running", {"prompt_id": detail.get("prompt_id")})
                elif kind == "admission" and not run.admitted:
                    run.admitted = True
                    self._update_task(run, delivery=DeliveryOutcome.ADMITTED)
                    self._note(
                        run,
                        "task_admitted",
                        {"provider_message_id": detail.get("provider_message_id")},
                    )
                    if run.grant.is_activation:
                        self._commit_activation(run, detail)
                elif kind == "session_change_unauthorized":
                    self._retire_session_change(run, detail)
                elif kind == "config_changed":
                    self._hold_once(
                        run,
                        HoldKind.CONFIG_CHANGED,
                        f"Claude Code's configuration changed during task {run.task_id}; the "
                        "launcher froze it",
                    )
                elif kind == "init" and detail.get("matched") is True:
                    self._session_verified(run)
                elif kind == "work_closed" and detail.get("cause") in DEADLINE_REACHED_CAUSES:
                    run.launcher_deadline_at = _record_at(record) or self._now()
                elif kind in NOTED_RECORDS:
                    self._note(run, kind, dict(detail))
                elif kind in ENDED_RECORDS:
                    ended = True
            if ended or run.launcher_deadline_at is not None:
                # The launcher's record of the dispatch: the outcome once its process ended,
                # and the deadline it enforced once it closed the work at it (published first).
                try:
                    found = launcher.dispatch(run.dispatch_id)
                except LinkError:
                    self._sleep(DISPATCH_POLL_SECONDS)
                    continue
                document = found.get("document") if isinstance(found, dict) else None
                self._launcher_deadline_closed(run, document)
                outcome = document.get("outcome") if isinstance(document, dict) else None
                if ended and isinstance(outcome, dict):
                    evidence = document.get("worker_skill") if isinstance(document, dict) else None
                    return {**outcome, "worker_skill": evidence}
                if ended and (found is None or found.get("state") in {"ended", "closed"}):
                    return None
            if not ended and run.start_unconfirmed and self._now() >= run.grant.deadline_at:
                proven = self._never_started(run)
                if proven is not None:
                    return proven
            self._sleep(DISPATCH_POLL_SECONDS)

    def _launcher_deadline_closed(self, run: DispatchRun, document: object) -> None:
        """R2 section 6.1: the launcher closed the dispatch's work at its deadline
        (``work_closed``, kept as *run*'s ``launcher_deadline_at``): ``deadline_reached``,
        observed by the launcher at its record's time, with the deadline it enforced, which its
        record of the dispatch (*document*) states once an extension's commit moved it."""
        at = run.launcher_deadline_at
        if at is None:
            return
        found = document if isinstance(document, Mapping) else None
        self._publish_deadline(
            run.task_id, _launcher_deadline(found, run.grant.deadline_at), "launcher", at
        )
        run.launcher_deadline_at = None

    def executor_deadline(self, task_id: str, found: Mapping[str, Any] | None) -> None:
        """R2 section 6.1: the executor's statement of the task's dispatch (*found*) shows its
        deadline action begun (``deadline_begun``): ``deadline_reached``, observed by the
        executor, with the deadline it enforced, at the host's time of reading (the statement
        keeps none). Called wherever the statement is read anyway: by the reports thread and
        while termination is awaited."""
        if found is None or found.get("deadline_begun") is not True:
            return
        deadline = _worker_deadline(found)
        if deadline is not None:
            self._publish_deadline(task_id, deadline, "executor", self._now())

    def deadlines_by_host_clock(self) -> None:
        """R2 section 6.1: while the launcher's or the executor's link is down, the host's own
        clock observes the deadlines: ``deadline_reached`` (``host_clock``) for each dispatched
        task not settled whose recorded deadline passed, on a synchronized clock only (an
        unsynchronized one bounds nothing, section 6.6). Run by the reports thread; with both
        links up, the components enforcing the deadline observe it."""
        if self._launcher.up and self._executor.up:
            return
        now = self._now()
        due: list[tuple[str, datetime]] = []
        for task in self._store.dispatched_tasks():
            deadline = task.deadline_at
            if deadline is not None and now >= deadline:
                due.append((task.task_id, deadline))
        if not due or not self._synchronized():
            return
        for task_id, deadline in due:
            self._publish_deadline(task_id, deadline, "host_clock", now)

    def _publish_deadline(
        self, task_id: str, deadline: datetime, observed_by: str, at: datetime
    ) -> None:
        """Append ``deadline_reached`` (R2 section 6.1) once per deadline of *task_id*, by
        whichever observer sees it first: the deadline, the observer, when, and the extension
        sent whose outcome is not known yet (``extension_pending``), which decides whether the
        work goes on past *deadline*. Never retracted."""
        stamp = format_time(deadline)
        for row in self._store.events_of(task_id, (EventKind.DEADLINE_REACHED.value,)):
            found = row.document.get("payload")
            if isinstance(found, Mapping) and found.get("deadline_at") == stamp:
                return  # published already: the usual case, read without the lock
        with self._lock:
            task = self._store.task(task_id)
            if task is None:
                return
            sent = next(
                (
                    row
                    for row in reversed(self._store.extensions_of(task_id))
                    if row.outcome == ExtensionOutcome.SENT.value
                ),
                None,
            )
            pending: dict[str, str] | None = None
            if sent is not None and sent.document.get("sent"):
                to = sent.document.get("new_deadline")
                if isinstance(to, str):
                    pending = {"decision_id": sent.decision_id, "to": to}
            payload = {
                "deadline_at": stamp,
                "observed_by": observed_by,
                "at": format_time(at),
                "extension_pending": pending,
            }
            self._events.append_unless(
                task, EventKind.DEADLINE_REACHED, payload, same=("deadline_at",)
            )

    def _session_verified(self, run: DispatchRun) -> None:
        """R2 section 6.1: the launcher's ``init`` showed the session the dispatch was granted;
        ``session_verified`` is appended once per task, a follower reading the record again
        after a restart adding nothing."""
        with self._lock:
            task = self._store.task(run.task_id)
            if task is not None:
                self._events.append_once(
                    task, EventKind.SESSION_VERIFIED, {"claude_session_id": run.grant.session_id}
                )

    def _retire_session_change(self, run: DispatchRun, detail: Mapping[str, Any]) -> None:
        """Section 5.7's start gate: the launcher froze an unauthorized session change. An
        id the CLI allocated for it is recorded and retired, so it is never selected,
        created or adopted. An existing session the host knows keeps its id and its last
        trusted history (D31): what the attempt appended goes to the launcher's quarantine,
        never resumed or selected (``quarantined`` on the task)."""
        found = detail.get("retired_id")
        if not is_uuid(found) or found == run.grant.session_id:
            return
        session_id = str(found)
        now = self._now()
        with self._lock, self._store.transaction():
            if self._store.is_retired(session_id):
                return
            if self._store.session(session_id) is not None:
                self._store.record(
                    "session_resume_rejected",
                    now,
                    epoch=self._epoch.value,
                    subject=run.task_id,
                    detail={
                        "dispatch_id": run.dispatch_id,
                        "session_id": session_id,
                        "source": detail.get("source"),
                    },
                )
                return
            self._store.retire(session_id, "session", "session_change_unauthorized", now)
            self._store.record(
                "session_id_retired",
                now,
                epoch=self._epoch.value,
                subject=run.task_id,
                detail={
                    "dispatch_id": run.dispatch_id,
                    "session_id": session_id,
                    "reason": "session_change_unauthorized",
                    "source": detail.get("source"),
                },
            )

    def _never_started(self, run: DispatchRun) -> dict[str, Any] | None:
        """Section 8.6's first case for a ``start`` left unanswered past the deadline: the
        dispatch closed (so a ``start`` still in flight is refused, ``dispatch_closed``) and
        its record holding no start: no process ran and the prompt never left. ``None``
        while that is not established; the next poll asks again."""
        launcher = self._launcher
        try:
            found = launcher.dispatch(run.dispatch_id)
        except LinkError:
            return None
        document = found.get("document") if isinstance(found, dict) else None
        if found is None or not isinstance(document, dict):
            return None
        if isinstance(document.get("start"), dict):
            return None  # it started: the record says how it ends
        if found.get("state") != "closed":
            self._deliver(
                lambda: launcher.send(
                    LauncherCommandKind.CLOSE_DISPATCH, {"dispatch_id": run.dispatch_id}
                ),
                launcher.resend,
                launcher.command_status,
                COMMAND_BUDGET_SECONDS,
            )
            return None  # read once more, closed
        run.dispatch_maybe_open = False
        run.process_possible = False
        return {
            "state": "not_started",
            "error_code": ErrorCode.NOT_STARTED.value,
            "message": "The launcher never took the start; its dispatch closed after the "
            "deadline with no process started.",
            "response": None,
            "delivery": DeliveryOutcome.NOT_RELEASED.value,
            "exit_code": None,
            "cgroup_empty": True,
        }

    def _settle(self, run: DispatchRun, outcome: dict[str, Any] | None) -> None:
        """Section 8.2 steps 5 and 7: R1's success rule on the final ``result``, which must
        report the target session, as the launcher states the outcome; the delivery as its
        record establishes it. The executor report and the worker skill's labels (R2 section
        6.5) are written in the same transaction, and never changed afterwards: the store
        refuses any later write that would change the settled outcome
        (:meth:`AuthorityStore.put_task`), whatever the worker reported."""
        if outcome is None:
            # An ended dispatch without its outcome: the record is not intact, so the outcome
            # is unknown (section 8.6's last case), never ``not_started``.
            outcome = {
                "error_code": ErrorCode.OUTCOME_UNKNOWN.value,
                "message": "The launcher's record of the dispatch ended without its outcome.",
                "delivery": DeliveryOutcome.UNKNOWN.value,
            }
        run.launch_empty = outcome.get("cgroup_empty") is True
        try:
            delivery = DeliveryOutcome(str(outcome.get("delivery")))
        except ValueError:
            delivery = DeliveryOutcome.UNKNOWN
        if run.admitted:
            delivery = DeliveryOutcome.ADMITTED
        found_result = outcome.get("result")
        result: dict[str, Any] = found_result if isinstance(found_result, dict) else {}
        reported = result.get("session_id") == run.grant.session_id
        code_text = outcome.get("error_code")
        response = outcome.get("response")
        message = outcome.get("message")
        changes: dict[str, Any]
        settle_reason: str | None = None
        if code_text is None and isinstance(response, str) and reported:
            changes = {
                "status": TaskStatus.SUCCEEDED,
                "response": response,
                "error": None,
                "outcome_class": OutcomeClass.SUCCEEDED,
                "session_verified": True,
            }
        else:
            if code_text is None and isinstance(response, str):
                code = ErrorCode.SESSION_MISMATCH
                message = f"The final result did not report session {run.grant.session_id}."
            else:
                try:
                    code = ErrorCode(str(code_text))
                except ValueError:
                    code = ErrorCode.EXECUTOR_FAILED
            if run.admitted and code is ErrorCode.NOT_STARTED:
                # A dispatch the host recorded as admitted is never not_started (section 8.6).
                code = ErrorCode.OUTCOME_UNKNOWN
                message = "The launcher's record contradicts the admission the host recorded."
            text = message if isinstance(message, str) and message.strip() else code.value
            if code is ErrorCode.EXECUTION_TIMEOUT:
                last = self._extension_outcome(run.task_id)
                if last is not None and last[1] == ExtensionOutcome.NOT_PROPAGATED.value:
                    # IT-15: the task ends at the old deadline; the reason says why.
                    settle_reason = "extension_not_propagated"
                    text = (
                        f"{text} Extension {last[0].decision_id} was not propagated "
                        f"(extension_not_propagated): the deadline stayed "
                        f"{last[0].document.get('old_deadline')}."
                    )
            changes = {
                "status": code.category,
                "response": None,
                "error": ErrorDetail(code, text),
                "outcome_class": _outcome_class(code),
                "session_verified": reported,
            }
        report = executor_report(outcome)
        labels = worker_skill_labels(outcome.get("worker_skill"))
        now = self._now()
        with self._lock:
            task = self._require_task(run.task_id)
            skill = task.worker_skill
            if labels is not None:
                install_id, installed, selected, invoked = labels
                skill = replace(
                    skill,
                    install_id=install_id,
                    installed=installed,
                    selected=selected,
                    invoked=invoked,
                )
            settled = task.with_changes(
                **changes,
                delivery=delivery,
                dispatch_state=DispatchState.SETTLED,
                settled_at=now,
                executor_report=report,
                worker_skill=skill,
            )
            with self._store.transaction():
                self._store.put_task(settled)
                self._store.record(
                    "task_settled",
                    now,
                    epoch=self._epoch.value,
                    subject=run.task_id,
                    detail={
                        "dispatch_id": run.dispatch_id,
                        "status": settled.status.value,
                        "code": None if settled.error is None else settled.error.code.value,
                        "outcome_class": changes["outcome_class"].value,
                        "delivery": delivery.value,
                        "exit_code": outcome.get("exit_code"),
                        "reason": settle_reason,
                    },
                )
                self._prune(now)
        self._refresh_enforcement(run)
        if changes["outcome_class"] is OutcomeClass.UNKNOWN and not self._activation_uncertain(run):
            self._hold_once(run, HoldKind.OUTCOME_UNKNOWN, "the task's outcome is unknown")

    def _activation_uncertain(self, run: DispatchRun) -> bool:
        """Whether an unknown outcome is an uncommitted activation's: X then waits in its own
        hold, ``activation_uncertain``, instead of ``outcome_unknown`` (section 8.4 step 5 and
        section 6.5's table); a committed activation's first task is an ordinary task."""
        transition_id = run.grant.transition_id
        return transition_id is not None and self._stays_uncertain(transition_id, run)

    def _not_started(self, run: DispatchRun, code: ErrorCode, message: str, reason: str) -> None:
        """Settle a dispatched task whose prompt never left: the record proves it (section
        6.5, ``confirmed_failure``; delivery ``not_released``)."""
        now = self._now()
        with self._lock:
            task = self._require_task(run.task_id)
            if task.is_settled:
                return
            settled = task.with_changes(
                status=code.category,
                error=ErrorDetail(code, message),
                outcome_class=OutcomeClass.CONFIRMED_FAILURE,
                delivery=DeliveryOutcome.NOT_RELEASED,
                dispatch_state=DispatchState.SETTLED,
                settled_at=now,
            )
            with self._store.transaction():
                self._store.put_task(settled)
                self._store.clear_task_prompt(run.task_id)
                self._store.record(
                    "task_settled",
                    now,
                    epoch=self._epoch.value,
                    subject=run.task_id,
                    detail={
                        "dispatch_id": run.dispatch_id,
                        "status": settled.status.value,
                        "code": code.value,
                        "reason": reason,
                        "outcome_class": OutcomeClass.CONFIRMED_FAILURE.value,
                        "delivery": DeliveryOutcome.NOT_RELEASED.value,
                    },
                )
                self._prune(now)

    def _close_both(self, run: DispatchRun, *, launcher_too: bool = True) -> None:
        """Section 8.2 step 7: the dispatch closes at the launcher and at the executor. An
        activation left uncertain keeps its dispatch open at the launcher (*launcher_too*
        ``False``) until you resolve it: closing it there retires the attempt (D31)."""
        launcher = self._launcher
        executor = self._executor
        payload = {"dispatch_id": run.dispatch_id}
        closed: dict[str, str | None] = {
            "launcher": None if launcher_too else "kept_until_resolved",
            "executor": None,
        }
        if launcher_too and run.dispatch_maybe_open:
            receipt = self._deliver(
                lambda: launcher.send(LauncherCommandKind.CLOSE_DISPATCH, payload),
                launcher.resend,
                launcher.command_status,
                COMMAND_BUDGET_SECONDS,
            )
            closed["launcher"] = None if receipt is None else receipt.state.value
        if run.tools_maybe_open:
            receipt = self._deliver(
                lambda: executor.send(ExecutorCommandKind.CLOSE_TOOLS, payload),
                executor.resend,
                executor.command_status,
                COMMAND_BUDGET_SECONDS,
            )
            closed["executor"] = None if receipt is None else receipt.state.value
        self._note(run, "dispatch_closed", closed)

    def _await_termination(self, run: DispatchRun) -> None:
        """Release the slot only when termination is verified (sections 6.7, 8.2 step 6): the
        launch side's cgroup empty, and the executor's tool tree ended. Each statement of the
        executor read meanwhile also shows whether it began its deadline action
        (``deadline_reached``, R2 section 6.1)."""
        if not run.process_possible:
            self._terminated(run, 0)
            return
        if not run.launch_empty:
            self._hold_once(
                run,
                HoldKind.ORPHAN_RUNNING,
                f"the launcher did not confirm dispatch {run.dispatch_id}'s cgroup empty",
            )
            return
        executor = self._executor
        while True:
            self._check_closing()
            try:
                found = executor.dispatch(run.dispatch_id)
            except LinkError:
                self._sleep(DISPATCH_POLL_SECONDS)
                continue
            self.executor_deadline(run.task_id, found)
            if found is None:
                if run.tools_maybe_open:
                    # It opened the tools, yet has no record of them: nothing proves they ended.
                    self._hold_once(
                        run,
                        HoldKind.LEFTOVER_RUNNING,
                        f"the executor has no record of dispatch {run.dispatch_id}",
                    )
                    return
                self._terminated(run, 0)
                return
            termination = found.get("termination")
            state = found.get("state")
            if isinstance(termination, dict) and termination.get("state") == "verified":
                self._detected(run, found)
                ended = termination.get("leftovers_ended")
                self._terminated(run, ended if isinstance(ended, int) else 0)
                return
            pids = found.get("leftover_pids")
            if state == "draining" and isinstance(pids, list) and not run.leftovers_noted:
                run.leftovers_noted = True
                leftover = tuple(pid for pid in pids if isinstance(pid, int) and pid > 0)
                self._update_task(run, leftover_pids=leftover)
                self._note(run, "task_draining", {"leftover_pids": len(leftover)})
            if (
                state in {"leftover_running", "lost"}
                and isinstance(termination, dict)
                and termination.get("state") == "unverified"
            ):
                if HoldKind.LEFTOVER_RUNNING.value not in run.holds:
                    self._refresh_enforcement(run)  # the worker's exit: unknown
                self._hold_once(
                    run,
                    HoldKind.LEFTOVER_RUNNING,
                    f"the executor could not confirm dispatch {run.dispatch_id}'s leftovers ended",
                )
            self._sleep(DISPATCH_POLL_SECONDS)

    def _detected(self, run: DispatchRun, document: Mapping[str, Any]) -> None:
        """Section 8.5's detection, from the executor's document of the ended dispatch: each
        Claude Code copy its tools started (``nested_run``: contained, never prevented; in
        your timeline under the task, since the task record has no field for it), and a
        foreign run seen while it ran, which opens ``profile_violation``. Agent-writable
        evidence, never proof of prevention."""
        nested = document.get("nested")
        for entry in nested if isinstance(nested, list) else []:
            if isinstance(entry, dict):
                self._note(run, "nested_run", {**entry, "contained": True})
        foreign = document.get("foreign_seen")
        if isinstance(foreign, list) and foreign:
            self._hold_once(
                run,
                HoldKind.PROFILE_VIOLATION,
                f"a Claude Code process ran as the tool user outside every dispatch's tree "
                f"while task {run.task_id} ran",
            )

    def _terminated(self, run: DispatchRun, leftovers_ended: int) -> None:
        now = self._now()
        with self._lock:
            task = self._require_task(run.task_id)
            ended = task.with_changes(
                termination=Termination(TerminationState.VERIFIED, now, leftovers_ended),
                leftover_pids=(),
            )
            with self._store.transaction():
                self._store.put_task(ended)
                self._store.record(
                    "termination_verified",
                    now,
                    epoch=self._epoch.value,
                    subject=run.task_id,
                    detail={"dispatch_id": run.dispatch_id, "leftovers_ended": leftovers_ended},
                )
                self._prune(now)
            if self._slot == run.task_id:
                self._slot = None
        if run.process_possible:
            self._refresh_enforcement(run)  # both exits are known now

    def _deliver(
        self,
        send: Callable[[], tuple[Any, CommandReceipt | None]],
        resend: Callable[[Any], CommandReceipt | None],
        status: Callable[[str], CommandReceipt | None],
        budget_seconds: float,
    ) -> CommandReceipt | None:
        """Send one command and obtain its final receipt: a lost answer is asked for by the
        command's id before anything else (section 8.2 step 1), and the same command (same
        id and sequence) is sent again only when it was never received; until the budget or
        the host's stop. ``None`` (or an ``applying`` receipt): not obtained."""
        try:
            command, receipt = send()
        except LinkError:
            return None
        until = time.monotonic() + budget_seconds
        while receipt is None or not receipt.state.is_final:
            if time.monotonic() > until:
                return receipt
            self._sleep(DISPATCH_POLL_SECONDS)
            try:
                found = status(command.command_id)
            except LinkError:
                continue
            receipt = resend(command) if found is None else found
        return receipt

    def _update_task(self, run: DispatchRun, **changes: Any) -> None:
        with self._lock:
            task = self._require_task(run.task_id)
            with self._store.transaction():
                self._store.put_task(task.with_changes(**changes))

    def _prune(self, now: datetime) -> None:
        """D15, in the transaction of a settlement or a verified termination (under the lock):
        every settled task beyond the ``retained_tasks`` most recent (by ``settled_at``) becomes
        its tombstone. Its response text goes; status, outcome class, error, digests and ids
        stay, so a replay after pruning never runs twice (section 8.6), and a v1-submitted task
        is kept whole or not at all (section 7.7). A dispatched task whose termination is still
        pending is left to a later pass: its record is still being written. One timeline entry
        per pass, ids and counts only (section 8.7)."""
        pruned = [
            task
            for task in self._store.settled_tasks_beyond(self._retained)
            if task.dispatch_id is None or task.termination.state is not TerminationState.PENDING
        ]
        if not pruned:
            return
        for task in pruned:
            self._store.put_task(task.tombstone())
        self._store.record(
            "tasks_pruned",
            now,
            epoch=self._epoch.value,
            detail={
                "count": len(pruned),
                "retained": self._retained,
                "task_ids": [task.task_id for task in pruned],
            },
        )

    def _note(self, run: DispatchRun, kind: str, detail: Mapping[str, Any]) -> None:
        with self._lock, self._store.transaction():
            self._store.record(
                kind,
                self._now(),
                epoch=self._epoch.value,
                subject=run.task_id,
                detail={"dispatch_id": run.dispatch_id, **detail},
            )

    def _hold_once(self, run: DispatchRun, kind: HoldKind, detail: str) -> None:
        if kind.value in run.holds:
            return
        run.holds.add(kind.value)
        self.open_hold(
            kind,
            detail,
            engagement_id=run.grant.engagement_id,
            task_id=run.task_id,
            session_id=run.grant.session_id,
        )

    def _require_task(self, task_id: str) -> TaskRecord:
        task = self._store.task(task_id)
        if task is None:
            raise StorageUnavailableError(f"task {task_id} is missing from the store")
        return task

    def _check_closing(self) -> None:
        if self._closing.is_set():
            raise StoppingError

    def _sleep(self, seconds: float) -> None:
        if self._closing.wait(seconds):
            raise StoppingError

    # --- R3: the launcher's terminals (sections 6.2 and 6.4) -----------------------------

    def terminal_page(
        self,
        snapshot: LauncherTerminals,
        turns: tuple[Mapping[str, Any], ...],
        ended: tuple[LauncherTerminal, ...],
    ) -> None:
        """The launcher terminal follower's listener (R3 sections 6.2 and 6.4): one page of the
        launcher's record, or one seed of the view, taken whole in one transaction.

        At a seed (the follower's first, and each after a rebase of the launcher's record), each
        turn the host holds as not ended whose terminal is not the seed's live one is settled
        ``unknown`` (:meth:`_settle_turns`): the follower reads on from the launcher's head, so
        what the launcher recorded of such a turn before it is never read, and a turn ends with
        its process at the latest. The page's ``turn`` entries are then applied to the host's
        turns (:func:`apply_turns`). Once that is committed, the snapshot is this authority's
        view, the executor dispatch of each terminal whose run the page saw end is noted to
        close, as is the last ended terminal's at a seed, and a seed asks for a listing of the
        executor's processes (:meth:`close_processes`). A failure of the store raises, so the
        follower hands the same page again, and nothing is noted."""
        with self._lock:
            previous = self._terminals
            seeded = previous is None or snapshot.seeds != previous.seeds
            now = self._now()
            with self._store.transaction():
                if seeded:
                    self._settle_turns(snapshot, now)
                apply_turns(
                    self._store,
                    turns,
                    now,
                    link=self._launcher.name,
                    record_instance=snapshot.instance_id,
                )
            self._terminals = snapshot
            closing = [terminal.exec_dispatch_id for terminal in ended]
            if seeded:
                self._listings_wanted += 1
                if snapshot.last_ended is not None:
                    closing.append(snapshot.last_ended.exec_dispatch_id)
            for dispatch_id in closing:
                self._to_close.setdefault(dispatch_id, None)

    def _settle_turns(self, snapshot: LauncherTerminals, now: datetime) -> None:
        """At a seed of the launcher's terminals, in the caller's transaction: each turn the host
        holds as not ended whose terminal is not *snapshot*'s live one moves to ``unknown``
        (``process_ended``), ended at *now* or at its opening if that is later, its document
        the launcher's record form with those facts; the timeline notes each
        (``turn_settled``)."""
        live = None if snapshot.live is None else snapshot.live.terminal_id
        for row in self._store.turns_in(LIVE_TURN_STATES):
            if row.terminal_id == live:
                continue
            ended_at = max(now, row.opened_at)
            if not self._store.advance_turn(
                row.turn_id,
                (row.state,),
                state=TurnState.UNKNOWN.value,
                at=now,
                document=_settled_turn(row, ended_at),
                ended_at=ended_at,
            ):
                continue
            self._store.record(
                "turn_settled",
                now,
                epoch=self._epoch.value,
                subject=row.turn_id,
                detail={
                    "terminal_id": row.terminal_id,
                    "from": row.state,
                    "reason": TURN_PROCESS_ENDED,
                },
            )
            LOG.warning(
                "turn %s of terminal %s was %s, and its terminal is not the live one: settled "
                "unknown (%s)",
                row.turn_id,
                row.terminal_id,
                row.state,
                TURN_PROCESS_ENDED,
            )

    def close_processes(self) -> int:
        """R3 section 6.2, the host's sweep (the reports thread): ``close_process`` for each
        executor dispatch noted to close, oldest first: a terminal's whose run ended
        (:meth:`terminal_page`), and, listed after each seed of the launcher's terminals, each
        process dispatch the executor holds open (or lost to its restart) that is neither the
        live terminal's nor opened by the host within :data:`PROCESS_GRACE`. A list as long as
        the executor gives, which named a dispatch to close, is read again at the next pass.
        Each close is recorded before it is sent, under an id derived from the dispatch and the
        executor's epoch, so it is recorded once per epoch however often the end is seen; one
        recorded before is asked for by that id first, and sent again only when the executor
        has no record of it under the epoch it was recorded with. A dispatch stays noted until
        the executor closed it or refused to; an answer under an earlier epoch is followed by
        a new close under the new one. The sweep waits while the executor's link is down, and
        stops at the first close the executor does not answer; one pass runs at a time. How
        many dispatches it closed."""
        with self._process_lock:
            return self._close_processes()

    def _close_processes(self) -> int:
        """One pass of :meth:`close_processes`, its caller holding ``_process_lock``."""
        executor = self._executor
        if not executor.up:
            return 0
        try:
            executor.prepare()
            self._list_processes()
        except LinkError as exc:
            LOG.info("the executor's process dispatches are closed later: %s", exc)
            return 0
        with self._lock:
            noted = list(self._to_close)
        closed = 0
        for dispatch_id in noted:
            if self._closing.is_set():
                break
            try:
                outcome = self._close_dispatch(dispatch_id)
            except LinkError as exc:
                LOG.info("the executor's process dispatches are closed later: %s", exc)
                break
            if outcome is None:
                continue
            with self._lock:
                self._to_close.pop(dispatch_id, None)
            closed += outcome
        return closed

    def _list_processes(self) -> None:
        """Note the process dispatches to close that the executor lists (:meth:`close_processes`),
        when a seed of the launcher's terminals asked for a listing not yet done and the
        launcher's link is up. The list is read before the view, so a terminal started
        meanwhile is seen live, and a dispatch the host opened within :data:`PROCESS_GRACE` is
        passed over. The listing is done unless the list was as long as the executor gives and
        named a dispatch to close. Raises :class:`LinkError` when the executor cannot be
        asked."""
        with self._lock:
            wanted = self._listings_wanted
            if wanted == self._listings_done or not self._launcher.up:
                return
        listed = self._executor.processes()
        with self._lock:
            view = self._terminals
            if view is None:
                return
            live = None if view.live is None else view.live.exec_dispatch_id
            since = self._now() - PROCESS_GRACE
            noted = False
            for process in listed:
                found = process.dispatch_id
                if found == live or found in self._to_close or self._opened_since(found, since):
                    continue
                self._to_close[found] = None
                noted = True
            if not (noted and len(listed) >= MAX_LISTED_PROCESSES):
                self._listings_done = wanted

    def _opened_since(self, dispatch_id: str, since: datetime) -> bool:
        """Whether the host recorded the executor's ``open_process`` for *dispatch_id* at *since*
        or later."""
        return any(
            row.link == "executor"
            and row.kind == ExecutorCommandKind.OPEN_PROCESS.value
            and row.recorded_at >= since
            for row in self._store.commands_for(dispatch_id)
        )

    def _close_dispatch(self, dispatch_id: str) -> int | None:
        """One noted dispatch's ``close_process`` (:meth:`close_processes`) under the executor's
        epoch, recorded before it is sent: 1 when the executor closed it, 0 when it refused to
        (it holds no such dispatch) or its answer is not one, ``None`` while it is still to be
        closed (an answer under an earlier epoch). Raises :class:`LinkError` when the executor
        did not answer."""
        executor = self._executor
        payload: dict[str, Any] = {"dispatch_id": dispatch_id}
        command: ExecutorCommand | None = None
        with self._lock, self._store.transaction():
            facts = executor.facts
            if facts is None:
                raise LinkError("the executor has answered no hello yet")
            command_id = _close_command_id(dispatch_id, facts.epoch)
            found = self._store.command(command_id)
            if found is None:
                command = executor.record(
                    ExecutorCommandKind.CLOSE_PROCESS, payload, command_id=command_id
                )
        receipt = None if found is None else _final_receipt(found)
        if found is not None and receipt is None:
            receipt = executor.command_status(command_id)
            if receipt is None:
                if found.receiver_epoch != facts.epoch:
                    return None
                try:
                    command = command_to_send(found.document)
                except ValueError as exc:
                    LOG.warning(
                        "the close of process dispatch %s cannot be sent: %s", dispatch_id, exc
                    )
                    return 0
        if command is not None:
            receipt = executor.resend(command)
        if receipt is None:
            raise LinkError(
                f"the executor did not answer the close of process dispatch {dispatch_id}"
            )
        return self._process_closed(dispatch_id, receipt, payload)

    def _process_closed(
        self, dispatch_id: str, receipt: CommandReceipt, payload: dict[str, Any]
    ) -> int | None:
        """The executor's answer to ``close_process`` for *dispatch_id* (:meth:`_close_dispatch`):
        1 for ``applied`` (closed), ``None`` for an answer not final yet or ``not_applied``
        (recorded under an earlier executor epoch: closed again under the new one), 0 for a
        refusal (``dispatch_unknown``: the executor holds no such dispatch) or an answer that
        is not one."""
        if not receipt.state.is_final:
            return None
        try:
            self._executor.process_answer(receipt, payload)
        except LinkError as exc:
            LOG.warning("%s; process dispatch %s is not asked about again", exc, dispatch_id)
            return 0
        if receipt.state is ReceiptState.APPLIED:
            LOG.info("the executor closed process dispatch %s", dispatch_id)
            return 1
        if receipt.state is ReceiptState.NOT_APPLIED:
            LOG.info(
                "the close of process dispatch %s was not applied (%s); it is closed again "
                "under the executor's epoch",
                dispatch_id,
                _reason(receipt),
            )
            return None
        LOG.info(
            "the executor did not close process dispatch %s (%s)", dispatch_id, _reason(receipt)
        )
        return 0

    # --- state ---------------------------------------------------------------------------

    def _require_engagement(self, engagement_id: str | None) -> Engagement:
        engagement = self._store.open_engagement()
        if engagement is None:
            raise AuthorityError(ErrorCode.NO_ENGAGEMENT, "No engagement is open.")
        if engagement_id is not None and engagement_id != engagement.engagement_id:
            raise AuthorityError(
                ErrorCode.ENGAGEMENT_MISMATCH,
                f"Engagement {engagement_id} is not the open one ({engagement.engagement_id}).",
            )
        return engagement

    def _require_quiet(self, engagement: Engagement) -> None:
        """A change you initiate waits for no other: no open transition, request or hold."""
        eid = engagement.engagement_id
        if self._open_holds(eid):
            raise AuthorityError(ErrorCode.SELECTION_HELD, "A hold is open; resolve it first.")
        transition = self._store.open_transition(eid)
        if transition is not None:
            raise AuthorityError(
                ErrorCode.TRANSITION_PENDING,
                f"Transition {transition.transition_id} is open ({transition.event}).",
            )
        request = self._store.open_request(eid)
        if request is not None:
            raise AuthorityError(
                ErrorCode.REQUEST_PENDING, f"Request {request.request_id} is open; decide it first."
            )

    def _interactive_refusal(self, engagement_id: str) -> ErrorCode | None:
        """Why a delegation of the engagement *engagement_id* is refused for its execution mode
        (R3 section 5.4): ``None`` in headless mode; in interactive mode
        ``terminal_unavailable`` when the launcher's terminals, as this authority last accepted
        them, have no live process, ``human_in_control`` when you hold its writer role, and
        ``terminal_not_ready`` otherwise, as no delegated turn is delivered to the terminal."""
        if self._store.execution_mode(engagement_id) is not ExecutionMode.INTERACTIVE:
            return None
        view = self._terminals
        live = None if view is None else view.live
        if live is None or live.process is None:
            return ErrorCode.TERMINAL_UNAVAILABLE
        if live.writer.owner is WriterOwner.HUMAN:
            return ErrorCode.HUMAN_IN_CONTROL
        return ErrorCode.TERMINAL_NOT_READY

    def _require_headless(self, engagement: Engagement) -> None:
        """A selection or session change you decide waits for headless mode (R3 section 5.4): in
        interactive mode it is refused with the code a delegation gets
        (:meth:`_interactive_refusal`), before anything is recorded."""
        code = self._interactive_refusal(engagement.engagement_id)
        if code is not None:
            raise AuthorityError(
                code, _interactive_message(code, "a session change waits for headless mode")
            )

    def _open_holds(self, engagement_id: str) -> list[RecoveryHold]:
        return [
            hold
            for hold in self._store.open_holds()
            if hold.engagement_id is None or hold.engagement_id == engagement_id
        ]

    def _working(self, engagement: Engagement, selection: SelectionRow | None) -> WorkingSummary:
        """The working state, exactly one (section 6.2): held, then unbound, then a transition,
        then a task in flight, then idle. R2 (section 6.6): while a task of the engagement is
        deferred for capacity, a transition's state or ``working`` has the reason
        ``report_capacity``."""
        eid = engagement.engagement_id
        transition = self._store.open_transition(eid)
        holds = [
            hold
            for hold in self._open_holds(eid)
            if not (
                hold.kind is HoldKind.DRAIN_PENDING
                and transition is not None
                and hold.transition_id == transition.transition_id
            )
        ]
        if holds:
            # A's drain hold of an open transition shows it activating; once the transition
            # closed, the hold holds the selection (reason drain_pending, D33).
            first = min(holds, key=lambda hold: hold.opened_at)
            return WorkingSummary(
                WorkingState.HELD, first.opened_at, task_id=first.task_id, reason=first.kind.value
            )
        if selection is None:
            return WorkingSummary(WorkingState.UNBOUND, engagement.created_at)
        tasks = self._store.open_tasks(eid)
        running = tasks[0].task_id if tasks else None
        deferred = any(task.deferred is not None for task in tasks) or (
            transition is not None and self._capacity.deferral(transition.first_task_id) is not None
        )
        if transition is not None:
            if is_waiting(transition):
                return WorkingSummary(
                    WorkingState.TRANSITION_PENDING,
                    transition.created_at,
                    task_id=running,
                    reason=REPORT_CAPACITY if deferred else WorkingState.TRANSITION_PENDING.value,
                )
            return WorkingSummary(
                WorkingState.ACTIVATING,
                transition.updated_at,
                task_id=transition.first_task_id,
                reason=REPORT_CAPACITY if deferred else WorkingState.ACTIVATING.value,
            )
        if tasks:
            return WorkingSummary(
                WorkingState.WORKING,
                tasks[0].accepted_at,
                task_id=running,
                reason=REPORT_CAPACITY if deferred else WorkingState.WORKING.value,
            )
        holder = self._slot
        held = None if holder is None else self._store.task(holder)
        if held is not None and held.engagement_id == eid:
            # Settled, its termination not yet verified: the slot stays taken (section 8.2).
            return WorkingSummary(
                WorkingState.DRAINING,
                held.settled_at or held.accepted_at,
                task_id=held.task_id,
                reason=WorkingState.DRAINING.value,
                leftover_pids=held.leftover_pids,
            )
        return WorkingSummary(WorkingState.IDLE, selection.committed_at)

    def _history_entry(self, row: SelectionRow) -> dict[str, Any]:
        transition = self._store.transition(row.transition_id)
        if transition is not None and transition.revision == row.revision:
            return transition.history_entry()
        return {
            "revision": row.revision,
            "transition_id": row.transition_id,
            "from_session_id": None,
            "to_session_id": row.session_id,
            "kind": None,
            "decision_id": None,
            "committed_at": format_time(row.committed_at),
        }

    def _executor_summary(self) -> dict[str, Any]:
        facts = self._executor.facts
        state = self._store.link_state("executor")
        return {
            "reachable": self._executor.up,
            "epoch": None if facts is None else facts.epoch,
            "last_applied_sequence": state.last_record_sequence,
        }

    def _enforcement_summary(self) -> dict[str, Any]:
        facts = self._launcher.facts
        return {
            "launcher": {
                "reachable": self._launcher.up,
                "instance": None if facts is None else facts.instance_id,
                "claude_code": self._launcher.claude_code,
                "open_dispatch": self._open_dispatch_id(),
                "gate_refusals_since_start": 0,
            },
            "relay": {"reachable": self._relay.up},
            # R2 section 6.6 (D20): the store as last measured, against its bounds.
            "host": {"physical": None if self._meter is None else self._meter.summary()},
        }

    def _open_dispatch_id(self) -> str | None:
        """The dispatch that holds the slot, if any."""
        holder = self._slot
        task = None if holder is None else self._store.task(holder)
        return None if task is None else task.dispatch_id


# --- helpers ---------------------------------------------------------------------------------


def _require_coordinator(key: MessageAuthenticator | None) -> CoordinatorKey:
    """*key*, the coordinator credential the request was signed with."""
    if not isinstance(key, CoordinatorKey):
        raise AuthorityError(
            ErrorCode.UNAUTHORIZED, "The request was not signed with a coordinator credential."
        )
    return key


def _enrolment_refusal(receipt: CommandReceipt) -> AuthorityError:
    """The launcher's refusal of an enrolment as the host answers it: ``invalid_request`` with
    the launcher's reason (``invalid_installation``, ``installation_in_project``,
    ``installation_writable``) and its message, or the first problems it found in the
    installation; ``skill_installation_conflict`` when its scope is not ``external``,
    ``launcher_unreachable`` when it did not apply the command at all."""
    message = receipt.detail.get("message")
    problems = receipt.detail.get("problems")
    reason = receipt.reason or receipt.state.value
    text = f"The launcher refused the enrolment ({reason})"
    if isinstance(message, str) and message:
        text += f": {message}"
    elif isinstance(problems, list) and problems:
        text += ": " + "; ".join(str(item) for item in problems[:MAX_SHOWN_PROBLEMS])
    if receipt.state is not ReceiptState.REFUSED:
        return AuthorityError(
            ErrorCode.LAUNCHER_UNREACHABLE, f"{text}. Run the enrolment again.", reason=reason
        )
    if reason == "scope_not_external":
        return AuthorityError(ErrorCode.SKILL_INSTALLATION_CONFLICT, f"{text}.", reason=reason)
    return AuthorityError(ErrorCode.INVALID_REQUEST, f"{text}.", reason=reason)


def reserved_prefix(prompt: str) -> bool:
    """``True`` when the prompt's first line is something the pinned CLI interprets locally."""
    first = prompt.split("\n", 1)[0].lstrip(" \t\r\ufeff")
    return first.startswith(RESERVED_PREFIXES)


def _check_timeout(timeout: object) -> None:
    """An execution timeout: an integer from 1 to the host's maximum."""
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 1:
        raise ValueError("execution_timeout_seconds must be an integer of at least 1")
    if timeout > MAX_EXECUTION_TIMEOUT_SECONDS:
        raise ValueError(
            "execution_timeout_seconds exceeds this server's maximum of "
            f"{MAX_EXECUTION_TIMEOUT_SECONDS} s"
        )


def _no_capacity(task: TaskRecord) -> None:
    """The capacity step's hook: nothing to obtain here. R2 takes the host's reservation and the
    executor's grant in the commitment's wait (section 6.6)."""


def _no_authority_hook(transition: SelectionTransition) -> None:
    """Nothing happens right before a transition's authority is recorded (fixtures act)."""


def _reason(receipt: CommandReceipt) -> str:
    return receipt.reason or receipt.state.value


def _start_failure(reason: str) -> ErrorCode:
    """The code of a refused ``start``: a failure the launcher names by its code
    (``session_unavailable``, ``config_changed``, ...), otherwise ``not_started``."""
    try:
        code = ErrorCode(reason)
    except ValueError:
        return ErrorCode.NOT_STARTED
    return code if code.category is TaskStatus.FAILED else ErrorCode.NOT_STARTED


def _outcome_class(code: ErrorCode) -> OutcomeClass:
    """Section 6.5's class of a failed outcome, from its code."""
    status = code.category
    if status is TaskStatus.TIMED_OUT:
        return OutcomeClass.TIMED_OUT
    if code is ErrorCode.EXECUTION_INTERRUPTED:
        return OutcomeClass.CONFIRMED_EXIT
    if status is TaskStatus.COMMUNICATION_ERROR:
        return OutcomeClass.UNKNOWN
    return OutcomeClass.CONFIRMED_FAILURE


def attested_problems(attested: AttestedContent, submission: TaskSubmission) -> list[str]:
    """What in the attested ``delegate`` command differs from the submitted task: the
    operation, the here-document form, the body and every option the task's fields bind."""
    problems = []
    if attested.operation != DELEGATE:
        problems.append("operation")
    if attested.arguments != ATTESTED_ARGUMENTS:
        problems.append("arguments")
    if attested.body_sha256 != submission.prompt_sha256:
        problems.append("body")
    bound: Sequence[tuple[str, str | None]] = (
        ("--task-id", submission.task_id),
        ("--session", submission.expected_session_id),
        (
            "--revision",
            None
            if submission.expected_selection_revision is None
            else str(submission.expected_selection_revision),
        ),
    )
    for name, value in bound:
        if attested.option(name) != value:
            problems.append(name)
    timeout = attested.option("--execution-timeout")
    if timeout is not None and timeout != str(submission.execution_timeout_seconds):
        problems.append("--execution-timeout")
    skill = submission.codex_skill
    options: Sequence[tuple[str, str | bool | None]] = (
        ("--skill-revision", None if skill is None else skill.revision),
        ("--skill-install-id", None if skill is None else skill.install_id),
        ("--no-worker-reports", None if submission.worker_reports else True),
        (
            "--worker-skill",
            None
            if submission.worker_skill is WorkerSkillMode.LOADED
            else submission.worker_skill.value,
        ),
        ("--follow-up-of", submission.follow_up_of),
    )
    for name, expected in options:
        if attested.option(name) != expected:
            problems.append(name)
    return problems


def request_attested_problems(
    attested: AttestedContent, submission: RequestSubmission
) -> list[str]:
    """What in the attested ``propose create`` or ``propose switch`` command differs from the
    submitted request: the operation, the target and the here-document form, the body and every
    option the request's fields bind."""
    problems = []
    if attested.operation != PROPOSE_OPERATIONS[submission.kind]:
        problems.append("operation")
    target = submission.target_session_id
    expected_arguments = ATTESTED_ARGUMENTS if target is None else (target, *ATTESTED_ARGUMENTS)
    if attested.arguments != expected_arguments:
        problems.append("arguments")
    if attested.body_sha256 != submission.brief_sha256:
        problems.append("body")
    revision = submission.expected_selection_revision
    bound: Sequence[tuple[str, str | None]] = (
        ("--request-id", submission.request_id),
        ("--purpose", submission.purpose),
        ("--session", submission.expected_session_id),
        ("--revision", None if revision is None else str(revision)),
    )
    for name, value in bound:
        if attested.option(name) != value:
            problems.append(name)
    timeout = attested.option("--execution-timeout")
    if timeout is not None and timeout != str(submission.execution_timeout_seconds):
        problems.append("--execution-timeout")
    return problems


def withdrawal_problems(attested: AttestedContent, request_id: str) -> list[str]:
    """What in the attested ``propose withdraw`` command line differs from this withdrawal."""
    problems = []
    if attested.operation != WITHDRAW_OPERATION:
        problems.append("operation")
    if attested.arguments != (request_id,):
        problems.append("arguments")
    if attested.body_sha256 is not None:
        problems.append("body")
    return problems


def reply_attested_problems(
    attested: AttestedContent, task_id: str, request: ReplyRequest
) -> list[str]:
    """What in the attested ``reply`` command differs from this reply (R2 section 6.3: the
    host's digest covers the task id, ``--question``, ``--reply-id`` and the body): the
    operation, the here-document form with the task id before it, the body and both
    options."""
    problems = []
    if attested.operation != REPLY:
        problems.append("operation")
    if attested.arguments != (task_id, *ATTESTED_ARGUMENTS):
        problems.append("arguments")
    if attested.body_sha256 != request.body_sha256:
        problems.append("body")
    bound = (("--question", request.question_event_id), ("--reply-id", request.reply_id))
    for name, value in bound:
        if attested.option(name) != value:
            problems.append(name)
    return problems


def context_from_launcher(
    answer: Mapping[str, Any], session_id: str | None, included: Sequence[str] | None
) -> tuple[DecisionContext, list[dict[str, Any]]]:
    """The ``context`` of a document selecting an existing session (*session_id*) or a new
    one (``None``: no history), from the launcher's ``/l1/context`` answer, and every
    instruction source the session would load, marked included or not. *included* is the
    paths you allow (``None``: all of them).

    Only instructions you include are authorized; by default nothing beyond the brief is (no
    instructions, skills, MCP servers, agents or added context), so a session that would load
    more is refused at the launcher's release check.
    """
    try:
        sources = [InstructionPiece.from_dict(item) for item in answer.get("instructions", [])]
        session = answer.get("session")
        history_value = session.get("history") if isinstance(session, Mapping) else None
        history = None if history_value is None else HistoryHead.from_dict(history_value)
        claude_code = answer.get("claude_code")
        builtin = answer.get("builtin_tools_sha256")
        if not isinstance(claude_code, str) or not isinstance(builtin, str):
            raise ValueError("the answer names no Claude Code version or built-in tools digest")
    except ValueError as exc:
        raise AuthorityError(
            ErrorCode.LAUNCHER_UNREACHABLE, f"The launcher's context answer is invalid: {exc}."
        ) from None
    if session_id is None and history is not None:
        raise AuthorityError(
            ErrorCode.LAUNCHER_UNREACHABLE,
            "The launcher's context answer for a new session carries a history.",
        )
    if session_id is not None and history is None:
        raise AuthorityError(
            ErrorCode.SESSION_NOT_FOUND,
            f"The launch sandbox holds no enrolled transcript for session {session_id}.",
        )
    paths = {piece.path for piece in sources}
    unknown = sorted(set(included or ()) - paths)
    if unknown:
        raise AuthorityError(
            ErrorCode.INVALID_REQUEST,
            "Not an instruction source of this session: " + ", ".join(unknown) + ".",
        )
    chosen = [piece for piece in sources if included is None or piece.path in included]
    try:
        context = DecisionContext(
            claude_code=claude_code,
            builtin_tools_sha256=builtin,
            instructions=tuple(chosen),
            history=history,
        )
    except ValueError as exc:
        raise AuthorityError(
            ErrorCode.LAUNCHER_UNREACHABLE, f"The launcher's context answer is invalid: {exc}."
        ) from None
    listing = [{**piece.to_dict(), "included": piece in chosen} for piece in sources]
    return context, listing


def _pages(read: Callable[[int], dict[str, Any]]) -> list[dict[str, Any]] | None:
    """Every record of a record stream's dispatch filter, page by page (``None`` when it
    cannot be read)."""
    records: list[dict[str, Any]] = []
    after = 0
    for _ in range(RECORD_PAGES):
        try:
            page = read(after)
        except LinkError:
            return None
        found = [item for item in page.get("records") or [] if isinstance(item, dict)]
        records.extend(found)
        sequences = [item["sequence"] for item in found if isinstance(item.get("sequence"), int)]
        if len(found) < RECORD_PAGE or not sequences:
            return records
        after = max(sequences)
    return records


def _record_bound(record: Mapping[str, Any] | None) -> BoundedInstant | None:
    if record is None or record.get("bound") is None:
        return None
    try:
        return BoundedInstant.from_dict(record.get("bound"))
    except ValueError:
        return None


def _record_detail(record: Mapping[str, Any] | None) -> dict[str, Any]:
    detail = None if record is None else record.get("detail")
    return detail if isinstance(detail, dict) else {}


def _endpoint_enforcement(
    records: Sequence[Mapping[str, Any]],
    deadline: datetime,
    causes: frozenset[str],
    endpoint: str,
) -> EndpointEnforcement | None:
    """One endpoint's enforcement of *deadline* from its records (section 6.6's six points):
    ``None`` when it never acted on a deadline. ``freeze_late`` from its own record;
    ``on_time`` when the freeze's confirmation has U at or before the deadline; ``unknown``
    otherwise (no bound, the freeze unconfirmed)."""
    first: dict[str, Mapping[str, Any]] = {}
    acted = False
    for record in records:
        kind = str(record.get("kind"))
        cause = _record_detail(record).get("cause") or _record_detail(record).get("reason")
        if kind in {"work_closed", "freeze_requested"} and cause in causes:
            acted = True
        if kind not in first:
            first[kind] = record
    if not acted:
        return None
    exit_kind = "exit_confirmed" if endpoint == "launcher" else "termination_verified"
    exit_record = first.get(exit_kind)
    if endpoint == "launcher" and _record_detail(exit_record).get("populated") is not False:
        exit_record = None
    deadline_ns = to_unix_ns(deadline)
    points: dict[str, BoundedInstant] = {"cutoff": BoundedInstant(deadline_ns, deadline_ns)}
    closure = first.get("work_closed") or first.get("freeze_requested")
    for name, point in (
        ("closure", closure),
        ("freeze_requested", first.get("freeze_requested")),
        ("freeze_confirmed", first.get("freeze_confirmed")),
        ("exit_confirmed", exit_record),
    ):
        bound = _record_bound(point)
        if bound is not None:
            points[name] = bound
    late = first.get("freeze_late")
    if late is not None:
        detail = _record_detail(late)
        lateness = detail.get("lateness_ns")
        return EndpointEnforcement(
            state=EnforcementState.FREEZE_LATE,
            deadline_at=deadline,
            points=points,
            lateness_ns=lateness if isinstance(lateness, int) else 0,
            cause=str(detail.get("cause") or "deadline"),
        )
    confirmed = points.get("freeze_confirmed")
    if confirmed is not None and confirmed.upper_ns <= deadline_ns:
        return EndpointEnforcement(
            state=EnforcementState.ON_TIME, deadline_at=deadline, points=points
        )
    return EndpointEnforcement(state=EnforcementState.UNKNOWN, deadline_at=deadline, points=points)


def _merged_enforcement(
    built: EndpointEnforcement, existing: EndpointEnforcement | None
) -> EndpointEnforcement:
    """An instrument's breach outranks a late freeze; its evidence text stays either way."""
    if existing is None:
        return built
    if existing.state is EnforcementState.CUTOFF_BREACH:
        return replace(existing, deadline_at=built.deadline_at, points=built.points)
    if existing.evidence is not None:
        return replace(built, evidence=existing.evidence)
    return built


def _record_at(record: Mapping[str, Any]) -> datetime | None:
    """When the launcher wrote *record* (its ``at``), or ``None`` where it states no time."""
    found = record.get("at")
    if not isinstance(found, str):
        return None
    try:
        return parse_time(found, "at")
    except ValueError:
        return None


def _launcher_deadline(document: Mapping[str, Any] | None, granted: datetime) -> datetime:
    """The deadline the launcher enforces: an extension's commit moved it (its dispatch row's
    ``effective_deadline_at``), otherwise the granted one."""
    found = None if document is None else document.get("effective_deadline_at")
    if isinstance(found, str):
        try:
            return parse_time(found, "effective_deadline_at")
        except ValueError:
            return granted
    return granted


def _worker_deadline(found: Mapping[str, Any] | None) -> datetime | None:
    """The deadline the exec service enforces: the one it adopted (``effective_deadline_at``)
    or the one it opened the tools with."""
    if found is None:
        return None
    for key in ("effective_deadline_at", "deadline_at"):
        value = found.get(key)
        if isinstance(value, str):
            try:
                return parse_time(value, key)
            except ValueError:
                continue
    return None


def _extension_facts(
    item: DeadlineExtension,
    launcher_document: Mapping[str, Any] | None,
    executor_found: Mapping[str, Any] | None,
) -> DeadlineExtension:
    """Each side's facts for one extension, apart (section 6.6): the deadline the exec service
    enforces for it (the new one only with its commit notice adopted) and each side's exit."""
    changes: dict[str, Any] = {}
    if executor_found is not None and item.outcome is not ExtensionOutcome.SENT:
        held = executor_found.get("extensions")
        records = (
            [entry for entry in held if isinstance(entry, dict)] if isinstance(held, list) else []
        )
        record = next(
            (entry for entry in records if entry.get("decision_id") == item.decision_id), None
        )
        adopted = record is not None and record.get("state") == "committed"
        changes["worker_deadline"] = item.new_deadline if adopted else item.deadline_seen
        termination = executor_found.get("termination")
        state = termination.get("state") if isinstance(termination, dict) else None
        if state == "verified":
            changes["worker_exit"] = "exit_confirmed"
        elif state == "unverified":
            changes["worker_exit"] = "exit_unknown"
    outcome = None if launcher_document is None else launcher_document.get("outcome")
    if isinstance(outcome, dict) and item.outcome is not ExtensionOutcome.SENT:
        empty = outcome.get("cgroup_empty")
        changes["launcher_exit"] = "exit_confirmed" if empty is True else "exit_unknown"
    return replace(item, **changes) if changes else item


def _observation(value: object) -> dict[str, Any]:
    """One instrument observation: ``effect`` (write, submission or response), ``at`` and,
    for a response, the time of the request it answers (``request_at``)."""
    if not isinstance(value, dict):
        raise AuthorityError(ErrorCode.INVALID_REQUEST, "An observation must be an object.")
    effect = value.get("effect")
    if effect not in INSTRUMENT_EFFECTS:
        raise AuthorityError(
            ErrorCode.INVALID_REQUEST, "An observation's effect is write, submission or response."
        )
    at = _order_time(value.get("at"), "at")
    request_at = value.get("request_at")
    return {
        "effect": effect,
        "at": at,
        "request_at": None if request_at is None else _order_time(request_at, "request_at"),
    }


def _shown(item: Mapping[str, Any], deadline: datetime) -> dict[str, Any]:
    request_at = item.get("request_at")
    return {
        "effect": item["effect"],
        "at": format_time(item["at"]),
        "after_ns": to_unix_ns(item["at"]) - to_unix_ns(deadline),
        "request_at": None if request_at is None else format_time(request_at),
    }


def _evidence_reports(current: EndpointEnforcement | None) -> list[Any]:
    """The instrument reports already on an endpoint's enforcement (its evidence text)."""
    if current is None or current.evidence is None:
        return []
    try:
        parsed = json.loads(current.evidence)
    except ValueError:
        return [{"text": current.evidence}]
    reports = parsed.get("reports") if isinstance(parsed, dict) else None
    return list(reports) if isinstance(reports, list) else [parsed]


def ceil_to_minute(moment: datetime) -> datetime:
    """*moment* rounded up to the whole minute (D13)."""
    floor = moment.replace(second=0, microsecond=0)
    return floor if floor == moment else floor + timedelta(minutes=1)


def _cutoff_time(
    order: Mapping[str, Any], now: datetime, default: timedelta | datetime = DEFAULT_CUTOFF
) -> datetime:
    """The first task's cutoff: as you give it (``cutoff`` or ``cutoff_in_seconds``), else
    *default*: a duration from now, rounded up to the minute, or a time kept as it is (D13).
    It is at most the host's maximum execution timeout away, counted to the minute."""
    given = order.get("cutoff")
    within = order.get("cutoff_in_seconds")
    if given is not None and within is not None:
        raise AuthorityError(
            ErrorCode.INVALID_REQUEST, "Give cutoff or cutoff_in_seconds, not both."
        )
    if given is not None:
        cutoff = _order_time(given, "cutoff")
    elif within is not None:
        if isinstance(within, bool) or not isinstance(within, int) or within < 60:
            raise AuthorityError(
                ErrorCode.INVALID_REQUEST, "cutoff_in_seconds must be an integer of at least 60."
            )
        cutoff = ceil_to_minute(now + timedelta(seconds=within))
    elif isinstance(default, datetime):
        cutoff = default
    else:
        cutoff = ceil_to_minute(now + default)
    if cutoff <= now:
        raise AuthorityError(ErrorCode.CUTOFF_PASSED, "The cutoff is not in the future.")
    if cutoff > ceil_to_minute(now + timedelta(seconds=MAX_EXECUTION_TIMEOUT_SECONDS)):
        raise AuthorityError(
            ErrorCode.INVALID_REQUEST,
            f"The cutoff is more than {MAX_EXECUTION_TIMEOUT_SECONDS} s away.",
        )
    return cutoff


def _approval_time(order: Mapping[str, Any], now: datetime, cutoff: datetime | None) -> datetime:
    """The approval expiry: as you give it, or 30 minutes from now; never after the cutoff."""
    given = order.get("approval_expires")
    if given is None:
        approval = now + DEFAULT_APPROVAL
        return approval if cutoff is None else min(approval, cutoff)
    approval = _order_time(given, "approval_expires")
    if approval <= now:
        raise AuthorityError(ErrorCode.INVALID_REQUEST, "approval_expires is not in the future.")
    if cutoff is not None and approval > cutoff:
        raise AuthorityError(
            ErrorCode.INVALID_REQUEST, "approval_expires must not be later than the cutoff."
        )
    return approval


def _order_time(value: object, name: str) -> datetime:
    if not isinstance(value, str):
        raise AuthorityError(ErrorCode.INVALID_REQUEST, f"{name} must be a UTC time.")
    try:
        moment = parse_time(value, name)
    except ValueError as exc:
        raise AuthorityError(ErrorCode.INVALID_REQUEST, f"{exc}.") from None
    return moment.replace(microsecond=moment.microsecond - moment.microsecond % 1000)


def _order_text(order: Mapping[str, Any], name: str) -> str:
    value = order.get(name)
    if not isinstance(value, str) or not value.strip():
        raise AuthorityError(ErrorCode.INVALID_REQUEST, f"{name} must be a non-blank string.")
    return value


def _order_optional_text(order: Mapping[str, Any], name: str) -> str | None:
    return None if order.get(name) is None else _order_text(order, name)


def _order_identity(order: Mapping[str, Any]) -> tuple[str, str]:
    """The ``decision_id`` (fresh, lowercase UUIDv4) and ``decided_by`` (a principal) of the
    document you ask for."""
    decision_id = _order_text(order, "decision_id")
    decided_by = _order_text(order, "decided_by")
    if not is_task_id(decision_id):
        raise AuthorityError(
            ErrorCode.INVALID_REQUEST, "decision_id must be a fresh lowercase UUID version 4."
        )
    if not PRINCIPAL_PATTERN.fullmatch(decided_by):
        raise AuthorityError(
            ErrorCode.INVALID_REQUEST, "decided_by must be a principal such as alice@macbook."
        )
    return decision_id, decided_by


def _included_instructions(value: object) -> list[str] | None:
    """``instructions``: ``"all"``, a list of paths, or absent (none included)."""
    if value is None:
        return []
    if value == "all":
        return None
    if isinstance(value, list) and all(isinstance(item, str) and item for item in value):
        return list(dict.fromkeys(value))
    raise AuthorityError(
        ErrorCode.INVALID_REQUEST, "instructions must be 'all' or a list of instruction paths."
    )


def _drain_view(row: DrainRow) -> dict[str, Any]:
    """A drain of A for the transition document: its state and release evidence."""
    document = row.document
    return {
        "drain_id": row.drain_id,
        "session_id": row.session_id,
        "state": row.state,
        "created_at": format_time(row.created_at),
        "updated_at": format_time(row.updated_at),
        "evidence": document.get("evidence"),
        "outcome": document.get("outcome"),
    }


def _decision_answer(decision: OperatorDecision, state: str) -> dict[str, Any]:
    return {
        "decision_id": decision.decision_id,
        "operation": decision.operation.value,
        "verdict": decision.verdict.value,
        "engagement_id": decision.engagement_id,
        "state": state,
    }


def _with_secret(stored: dict[str, Any], secret: str) -> dict[str, Any]:
    """The first answer only: the stored one plus the credential's secret."""
    shown = dict(stored)
    shown["credential"] = {**stored["credential"], "secret": secret}
    return shown


def _transition_summary(transition: SelectionTransition) -> dict[str, Any]:
    return {
        "transition_id": transition.transition_id,
        "kind": transition.kind.value,
        "event": transition.event.value,
        "closure": None if transition.closure is None else transition.closure.value,
        "from_session_id": transition.from_session_id,
        "to_session_id": transition.to_session_id,
        "revision": transition.revision,
        "committed_at": optional_time(transition.committed_at),
        "updated_at": format_time(transition.updated_at),
    }


def _activation_failure(last: SelectionTransition | None) -> dict[str, Any] | None:
    if last is None or last.closure not in FAILED_CLOSURES:
        return None
    return {
        "transition_id": last.transition_id,
        "closure": None if last.closure is None else last.closure.value,
        "at": format_time(last.updated_at),
    }


def _refusal_message(working: WorkingSummary) -> str:
    if working.reason == REPORT_CAPACITY:
        return (
            "A task waits for report capacity (report_capacity); no new task until it is "
            "dispatched or closed."
        )
    match working.state:
        case WorkingState.UNBOUND:
            return "No session is selected yet."
        case WorkingState.HELD:
            return f"A hold is open ({working.reason}); no new work until it is resolved."
        case WorkingState.TRANSITION_PENDING:
            return "An approved transition is pending; no new task until it has run."
        case WorkingState.ACTIVATING:
            return "A transition is activating its target; no new task until it ends."
        case WorkingState.DRAINING:
            return "The last task's processes are still being ended."
        case _:
            return f"Another task ({working.task_id}) is in flight; this host runs one at a time."


def _interactive_message(code: ErrorCode, tail: str) -> str:
    """The message of the interactive-mode refusal *code* (R3 section 5.4), ending in *tail*."""
    return f"The engagement is in interactive mode and {INTERACTIVE_REASONS[code]}; {tail}."


def _settled_turn(row: TurnRow, ended_at: datetime) -> dict[str, Any]:
    """*row*'s document as the host settles the turn ``unknown`` (``process_ended``) at
    *ended_at*: the launcher's record form, with that state, end time and reason."""
    return {
        **row.document,
        "state": TurnState.UNKNOWN.value,
        "ended_at": format_time(ended_at),
        "reason": TURN_PROCESS_ENDED,
    }


def _close_command_id(dispatch_id: str, epoch: str) -> str:
    """The id of the host's ``close_process`` for *dispatch_id* under the executor's *epoch*
    (R3 section 6.2): derived, so it is recorded once per epoch however often it is noted."""
    return str(uuid.uuid5(uuid.UUID(dispatch_id), f"close_process {epoch}"))


def _final_receipt(row: CommandRow) -> CommandReceipt | None:
    """*row*'s recorded receipt when it is readable and final; ``None`` otherwise."""
    if row.receipt is None:
        return None
    try:
        receipt = CommandReceipt.from_dict(row.receipt)
    except ValueError:
        return None
    return receipt if receipt.state.is_final else None


def _text(document: Mapping[str, Any], key: str) -> str:
    value = document.get(key)
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string")
    return value


def _optional_text(document: Mapping[str, Any], key: str) -> str | None:
    value = document.get(key)
    if value is not None and not isinstance(value, str):
        raise ValueError(f"{key} must be a string or null")
    return value


def _integer(document: Mapping[str, Any], key: str) -> int:
    value = document.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{key} must be an integer")
    return value


def _optional_integer(document: Mapping[str, Any], key: str) -> int | None:
    value = document.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{key} must be an integer or null")
    return value
