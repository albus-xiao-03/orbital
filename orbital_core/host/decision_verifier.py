"""Verification of your signed decisions, in the order of plan R1a section 8.3.

A decision is checked before anything acts on it, and the first failing check is the answer:

1. a known ``decision_id`` returns the stored response (identical bytes only), unless a host
   restart superseded that decision, whose bytes are then refused (``epoch_superseded``);
2. the document version is implemented and it has no unknown field (``decision_unsupported``);
3. ``authorization_epoch`` is the current epoch (``epoch_superseded``);
4. the signature verifies for ``decided_by`` in namespace ``orbital-decision@v1``, trusted as
   of ``decided_at``, which lies within the skew window (``decision_signature_invalid``);
5. the request it answers exists and is pending (``request_not_pending``);
6. the approval has not expired (``decision_expired``);
7. a first task's cutoff is still ahead (``cutoff_passed``), the approval expiry not after it
   (``decision_invalid``);
8. the document is the one this host issued, and its operation, target, engagement, purpose,
   brief, digest and first task equal the request's (``decision_mismatch``);
9. the authorized context is well formed, and every skill it lists is the engagement's
   registered worker skill, exactly (R2 section 8.1; ``decision_invalid``);
10. the source session and revision are the request's and the current selection's
    (``stale_decision``);
11. the CLI mode the target runs in is qualified for real briefs (``release_gate_unqualified``).

Steps 1 to 4 need no lock (:meth:`DecisionVerifier.authenticate`, which runs ``ssh-keygen``);
steps 1 and 3 are repeated and steps 5 to 11 run under the authority's lock
(:meth:`DecisionVerifier.check`), and the caller then records and consumes the decision, once,
under that same lock.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from orbital_core.bridges.models.decision_context import DecisionUnsupportedError
from orbital_core.bridges.models.decision_verdict import DecisionVerdict
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.operator_decision import (
    SIGNING_NAMESPACE,
    DecisionOperation,
    OperatorDecision,
)
from orbital_core.bridges.models.request_kind import RequestKind
from orbital_core.bridges.models.request_state import RequestState
from orbital_core.bridges.models.session_request import SessionRequest
from orbital_core.bridges.models.skill_installation import SkillInstallation
from orbital_core.bridges.models.utils import is_uuid
from orbital_core.bridges.utils import SignatureError, verify_ssh_signature
from orbital_core.host.authority_store import AuthorityStore, DecisionRow, IssuedDocument

MAX_DOCUMENT_BYTES = 4 * 1024 * 1024
DEFAULT_SKEW = timedelta(seconds=300)
# A recorded decision's state once a host restart superseded it (section 6.6).
SUPERSEDED_STATE = "superseded"
# The operations whose document needs the target's existing history (section 6.4).
_EXISTING_TARGET = {DecisionOperation.SWITCH, DecisionOperation.SELECT_EXISTING}
_FRESH_TARGET = {DecisionOperation.CREATE, DecisionOperation.CREATE_AND_SELECT}
_REQUEST_KINDS = {
    DecisionOperation.CREATE_AND_SELECT: RequestKind.CREATE_AND_SELECT,
    DecisionOperation.SWITCH: RequestKind.SWITCH,
}


class DecisionRefusedError(Exception):
    """A decision refused at one of section 8.3's checks; nothing was recorded or done."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class Replay:
    """A decision id already recorded with these exact bytes: its stored response."""

    response: dict[str, Any]


@dataclass(frozen=True, slots=True)
class AuthenticatedDecision:
    """A document of the current epoch, signed by a trusted key (steps 1 to 4 passed)."""

    decision: OperatorDecision
    raw: bytes
    signature: str
    fingerprint: str


@dataclass(frozen=True, slots=True)
class VerifiedDecision:
    """A decision that passed every check, ready to be recorded and applied once."""

    decision: OperatorDecision
    raw: bytes
    signature: str
    fingerprint: str
    issued: IssuedDocument


class DecisionVerifier:
    """Checks signed decision documents against your trusted signers and the host's state."""

    def __init__(
        self,
        trusted_signers: Path,
        ssh_keygen: str,
        *,
        skew: timedelta = DEFAULT_SKEW,
    ) -> None:
        self.trusted_signers = trusted_signers
        self.ssh_keygen = ssh_keygen
        self.skew = skew

    def verify(
        self,
        raw: bytes,
        signature: str,
        *,
        store: AuthorityStore,
        epoch: str,
        now: datetime,
        mode_qualified: bool,
    ) -> VerifiedDecision | Replay:
        """Every check in order: :meth:`authenticate`, then :meth:`check`."""
        first = self.authenticate(raw, signature, store=store, epoch=epoch, now=now)
        if isinstance(first, Replay):
            return first
        return self.check(first, store=store, epoch=epoch, now=now, mode_qualified=mode_qualified)

    def authenticate(
        self,
        raw: bytes,
        signature: str,
        *,
        store: AuthorityStore,
        epoch: str,
        now: datetime,
    ) -> AuthenticatedDecision | Replay:
        """Steps 1 to 4; raise :class:`DecisionRefusedError` at the first that fails. They read
        the store only for a known id, so they run before the authority takes its lock."""
        if not isinstance(raw, bytes) or not raw:
            raise DecisionRefusedError(ErrorCode.DECISION_INVALID, "the decision document is empty")
        if len(raw) > MAX_DOCUMENT_BYTES:
            raise DecisionRefusedError(
                ErrorCode.DECISION_INVALID, "the decision document is too large"
            )
        # 1. A known decision id: the stored response, for the very same bytes only.
        replay = _known(peek_decision_id(raw), raw, store)
        if replay is not None:
            return replay
        # 2. Must understand.
        decision = parse_decision(raw)
        # 3. The epoch.
        _check_epoch(decision, epoch)
        # 4. The signature, as of decided_at, within the skew window.
        fingerprint = self.check_signature(decision, raw, signature, now)
        return AuthenticatedDecision(decision, raw, signature, fingerprint)

    def check(
        self,
        authenticated: AuthenticatedDecision,
        *,
        store: AuthorityStore,
        epoch: str,
        now: datetime,
        mode_qualified: bool,
    ) -> VerifiedDecision | Replay:
        """Steps 1 and 3 again (another request may have recorded the id meanwhile), then
        steps 5 to 11. Call it under the authority's lock, so the state it reads cannot change
        before the decision is recorded."""
        decision = authenticated.decision
        raw = authenticated.raw
        replay = _known(decision.decision_id, raw, store)
        if replay is not None:
            return replay
        _check_epoch(decision, epoch)
        # 5. The request.
        request = None
        if decision.verdict is DecisionVerdict.DENY and not decision.operation.answers_request:
            raise DecisionRefusedError(
                ErrorCode.DECISION_INVALID, "only an answer to a request can be a denial"
            )
        if decision.request_id is not None:
            request = store.request(decision.request_id)
            pending = request is not None and (
                request.state is RequestState.PENDING
                or (
                    decision.operation is DecisionOperation.CANCEL_DEFERRED
                    and request.state is RequestState.APPROVED
                )
            )
            if request is None or not pending:
                state = "unknown" if request is None else request.state.value
                raise DecisionRefusedError(
                    ErrorCode.REQUEST_NOT_PENDING,
                    f"request {decision.request_id} is not pending (it is {state})",
                )
        # 6. Expiry.
        if now >= decision.approval_expires_at:
            raise DecisionRefusedError(ErrorCode.DECISION_EXPIRED, "the approval has expired")
        # 7. The first task's cutoff.
        if decision.first_task is not None:
            cutoff = decision.first_task.execution_cutoff_at
            if cutoff <= now:
                raise DecisionRefusedError(ErrorCode.CUTOFF_PASSED, "the signed cutoff has passed")
            if decision.approval_expires_at > cutoff:
                raise DecisionRefusedError(
                    ErrorCode.DECISION_INVALID, "the approval expires after the signed cutoff"
                )
        # 8. The document this host issued, and the request's fields.
        issued = store.issued(decision.decision_id)
        if issued is None or issued.document != raw:
            raise DecisionRefusedError(
                ErrorCode.DECISION_MISMATCH,
                "the signed bytes are not a document this host service issued",
            )
        if not decision.brief_digest_matches:
            raise DecisionRefusedError(
                ErrorCode.DECISION_MISMATCH, "brief_sha256 or brief_bytes does not match the brief"
            )
        if request is not None and decision.verdict is DecisionVerdict.APPROVE:
            self._match_request(decision, request)
        # 9. The context, and the engagement's registered worker skill (R2 section 8.1).
        if decision.verdict is DecisionVerdict.APPROVE:
            check_context(decision, store.active_worker_installation(decision.engagement_id))
        # 10. The source selection.
        if decision.source is not None:
            self._check_source(decision, request, store)
        # 11. The CLI mode of the target.
        approved_transition = (
            decision.operation.is_transition and decision.verdict is DecisionVerdict.APPROVE
        )
        if approved_transition and not mode_qualified:
            raise DecisionRefusedError(
                ErrorCode.RELEASE_GATE_UNQUALIFIED,
                "the launcher's CLI mode is not qualified for real briefs (D32)",
            )
        return VerifiedDecision(
            decision, raw, authenticated.signature, authenticated.fingerprint, issued
        )

    def check_signature(
        self, decision: OperatorDecision, raw: bytes, signature: str, now: datetime
    ) -> str:
        """Step 4: the fingerprint of the key that signed *raw*, or a refusal."""
        if decision.decided_at > now + self.skew:
            raise DecisionRefusedError(
                ErrorCode.DECISION_SIGNATURE_INVALID,
                "decided_at lies in the future beyond the skew window",
            )
        return self.verify_bytes(raw, signature, decision.decided_by, decision.decided_at)

    def verify_bytes(self, raw: bytes, signature: str, principal: str, at: datetime) -> str:
        """The signature over *raw* for *principal*, as of *at*; the start-up check uses it for
        every recorded decision (``integrity_failure`` otherwise)."""
        if not self.trusted_signers.is_file():
            raise DecisionRefusedError(
                ErrorCode.DECISION_SIGNATURE_INVALID,
                f"there are no trusted signers at {self.trusted_signers}",
            )
        try:
            return verify_ssh_signature(
                raw,
                signature,
                principal=principal,
                namespace=SIGNING_NAMESPACE,
                allowed_signers=self.trusted_signers,
                verify_time=at,
                ssh_keygen=self.ssh_keygen,
            )
        except SignatureError as exc:
            raise DecisionRefusedError(ErrorCode.DECISION_SIGNATURE_INVALID, str(exc)) from None

    def verify_recorded(self, row: DecisionRow) -> None:
        """Re-verify a recorded decision as of its own time (section 8.6's start-up check)."""
        self.verify_bytes(row.document, row.signature, row.decided_by, row.decided_at)

    @staticmethod
    def _match_request(decision: OperatorDecision, request: SessionRequest) -> None:
        if decision.operation is DecisionOperation.CANCEL_DEFERRED:
            # A cancellation (section 8.4 step 2) carries no brief or purpose: it names its
            # request and the transition that request's approval opened, in the request's
            # engagement.
            if (decision.engagement_id, decision.transition_id) != (
                request.engagement_id,
                request.transition_id,
            ):
                raise DecisionRefusedError(
                    ErrorCode.DECISION_MISMATCH,
                    f"the cancellation does not match request {request.request_id}'s engagement "
                    "and approved transition",
                )
            return
        mismatches = []
        expected_kind = _REQUEST_KINDS.get(decision.operation)
        if expected_kind is not None and request.kind is not expected_kind:
            mismatches.append("operation")
        if decision.engagement_id != request.engagement_id:
            mismatches.append("engagement")
        if decision.purpose != request.purpose:
            mismatches.append("purpose")
        if decision.brief != request.brief or decision.brief_sha256 != request.brief_sha256:
            mismatches.append("brief")
        if decision.first_task is not None and decision.first_task.task_id != request.first_task_id:
            mismatches.append("first task")
        if decision.target is not None and decision.target.session_id != request.target_id:
            mismatches.append("target")
        if decision.transition_id != request.transition_id:
            mismatches.append("transition")
        if mismatches:
            raise DecisionRefusedError(
                ErrorCode.DECISION_MISMATCH,
                f"the document does not match request {request.request_id}: "
                + ", ".join(mismatches),
            )

    @staticmethod
    def _check_source(
        decision: OperatorDecision, request: SessionRequest | None, store: AuthorityStore
    ) -> None:
        source = decision.source
        if source is None:
            return
        engagement = store.open_engagement()
        if engagement is None or engagement.engagement_id != decision.engagement_id:
            raise DecisionRefusedError(
                ErrorCode.STALE_DECISION, "the engagement the document names is not the open one"
            )
        selection = store.current_selection(engagement.engagement_id)
        current = (None, 0) if selection is None else (selection.session_id, selection.revision)
        if (source.claude_session_id, source.selection_revision) != current:
            raise DecisionRefusedError(
                ErrorCode.STALE_DECISION,
                "the selection has changed since the document was issued",
            )
        if source.codex_thread_id != engagement.codex_thread_id:
            raise DecisionRefusedError(
                ErrorCode.STALE_DECISION, "the document names another Codex thread"
            )
        if request is not None and (
            source.claude_session_id != request.expected_session_id
            or source.selection_revision != request.expected_selection_revision
        ):
            raise DecisionRefusedError(
                ErrorCode.STALE_DECISION, "the document's source is not the request's"
            )


def _known(decision_id: str, raw: bytes, store: AuthorityStore) -> Replay | None:
    """Step 1: the stored response of a recorded decision with these exact bytes. A decision a
    host restart superseded (section 6.6) is not answered as applied: its bytes belong to an
    earlier epoch, and its request answers again under a new document."""
    stored = store.decision(decision_id)
    if stored is None:
        return None
    if stored.document == raw:
        if stored.state == SUPERSEDED_STATE:
            raise DecisionRefusedError(
                ErrorCode.EPOCH_SUPERSEDED,
                "the decision was superseded when the host service restarted; fetch a new "
                "document for its request and sign it",
            )
        return Replay(stored.response)
    raise DecisionRefusedError(
        ErrorCode.DECISION_INVALID,
        f"decision id {decision_id} was already used for another document",
    )


def _check_epoch(decision: OperatorDecision, epoch: str) -> None:
    """Step 3: a document of another epoch is signed again."""
    if decision.authorization_epoch != epoch:
        raise DecisionRefusedError(
            ErrorCode.EPOCH_SUPERSEDED,
            "the document was issued in an earlier authorization epoch (the host service "
            "has restarted since); fetch a new document and sign it",
        )


def peek_decision_id(raw: bytes) -> str:
    """The ``decision_id`` of a document, read before anything else is checked (step 1)."""
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise DecisionRefusedError(
            ErrorCode.DECISION_INVALID, "the decision document is not JSON"
        ) from None
    decision_id = document.get("decision_id") if isinstance(document, dict) else None
    if not is_uuid(decision_id):
        raise DecisionRefusedError(
            ErrorCode.DECISION_INVALID, "the document has no valid decision_id"
        )
    return str(decision_id)


def parse_decision(raw: bytes) -> OperatorDecision:
    """Step 2: the document under the must-understand rules (the launcher applies the same)."""
    try:
        return OperatorDecision.from_bytes(raw)
    except DecisionUnsupportedError as exc:
        raise DecisionRefusedError(ErrorCode.DECISION_UNSUPPORTED, str(exc)) from None
    except ValueError as exc:
        raise DecisionRefusedError(ErrorCode.DECISION_INVALID, str(exc)) from None


def check_context(decision: OperatorDecision, registered: SkillInstallation | None) -> None:
    """Step 9: the authorized context fits the operation (section 6.4). A listed skill must
    be *registered*, the engagement's active worker skill registration, with exactly its
    install id, revision and per-file entries, listed once (R2 section 8.1)."""
    context = decision.context
    if context is None:
        return
    if context.skills:
        if registered is None:
            raise DecisionRefusedError(
                ErrorCode.DECISION_INVALID,
                "the context lists a skill, and no worker skill is registered for the engagement",
            )
        if len(context.skills) != 1 or not registered.matches(context.skills[0]):
            raise DecisionRefusedError(
                ErrorCode.DECISION_INVALID,
                "the context lists a skill other than the engagement's registered worker skill "
                f"(install id {registered.install_id}, revision {registered.revision}, exactly "
                "its files)",
            )
    if decision.operation in _FRESH_TARGET and context.history is not None:
        raise DecisionRefusedError(ErrorCode.DECISION_INVALID, "a fresh session has no history")
    if decision.operation in _EXISTING_TARGET and context.history is None:
        raise DecisionRefusedError(
            ErrorCode.DECISION_INVALID, "an existing session's document needs its history"
        )
    target = decision.target
    if target is not None and target.fresh != (decision.operation in _FRESH_TARGET):
        raise DecisionRefusedError(
            ErrorCode.DECISION_INVALID, "the target's freshness does not fit the operation"
        )
