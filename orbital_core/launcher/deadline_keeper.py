"""The launcher's deadline keeper (plan R1a 6.6, 7.4; D30): ``set_deadline``, the extension of a
running dispatch's deadline, with one authoritative outcome, the launcher's record.

An extension names its decision, the dispatch, the deadline it replaces and the new one. The
launcher service applies it in this order, each step recorded before the next acts:

1. **Received.** Only for a live dispatch whose effective deadline is the one replaced, and only
   before the launcher's fence: the old deadline minus m by its time bound, its deadline action
   not begun. At or past the fence it is ``refused: deadline_reached`` and the task ends at the
   old deadline; without a time bound, ``refused: time_bound_unavailable``. Otherwise it is
   recorded ``preparing`` and the command is answered ``applying``.
2. **Prepare.** ``deadline_prepare`` goes to the exec service over the control path. A prepared
   extension changes nothing there: the exec service keeps the old deadline.
3. **Commit.** With the exec service's prepare answer in hand and still before the fence, the
   commit record is written (``applied``, bound to the decision, the dispatch and both
   deadlines) and the run's effective deadline moves. Without one by then: ``not_propagated``,
   a failed preparation, which authorizes nothing, ever.
4. **Notice.** After ``applied``, ``deadline_commit`` goes over the control path. The exec
   service works past the old deadline only with the notice in hand before its own fence.

A copy under another command id is answered from the extension's record, kept by its decision
id, so a resend has no second effect; ``GET /l1/extensions/<decision id>`` returns the record.
At a launcher start, a record still ``preparing`` becomes ``not_propagated``
(``launcher_restarted``): its run ended with the previous incarnation before any commit.

The test profile's hold file can make the control path lose a message, as IT-15b's fixtures
need: ``deadline_prepare drop`` (the prepare lost), ``deadline_prepare drop_answer`` (its answer
lost: the exec service records it, the launcher never learns), ``deadline_commit drop`` (the
notice lost). A lost message costs the exchange's whole timeout, as on a real path.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Self

from orbital_core.bridges.models.launcher_command import (
    CommandReceipt,
    LauncherCommandKind,
    ReceiptState,
)
from orbital_core.bridges.models.time_bound import BoundedInstant, to_unix_ns
from orbital_core.bridges.models.utils import (
    format_time,
    read_time,
    read_uuid,
    require_exact_keys,
)
from orbital_core.launcher.exec_client import CONTROL_TIMEOUT_SECONDS, ControlError, control

# An extension's states in the launcher's record (KIND_EXTENSION, by decision id).
PREPARING = "preparing"
APPLIED = "applied"
REFUSED = "refused"
NOT_PROPAGATED = "not_propagated"
FINAL_STATES = frozenset({APPLIED, REFUSED, NOT_PROPAGATED})

KEYS = frozenset({"dispatch_id", "decision_id", "old_deadline", "new_deadline"})
PREPARE = "deadline_prepare"
COMMIT = "deadline_commit"
# The test profile's faults on the control path (the hold file's second word).
DROP = "drop"
DROP_ANSWER = "drop_answer"
FAULTS = frozenset({DROP, DROP_ANSWER})
# A prepare is attempted only with at least this long left before the fence.
MIN_PREPARE_SECONDS = 0.05

_RECEIPT_STATES = {
    PREPARING: ReceiptState.APPLYING,
    APPLIED: ReceiptState.APPLIED,
    REFUSED: ReceiptState.REFUSED,
    NOT_PROPAGATED: ReceiptState.NOT_PROPAGATED,
}


@dataclass(frozen=True, slots=True)
class Extension:
    """One ``set_deadline``: the decision, the dispatch, the deadline it replaces and the new
    one."""

    dispatch_id: str
    decision_id: str
    old_deadline: datetime
    new_deadline: datetime

    @property
    def old_ns(self) -> int:
        return to_unix_ns(self.old_deadline)

    @property
    def new_ns(self) -> int:
        return to_unix_ns(self.new_deadline)

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> Self:
        """Parse ``set_deadline``'s payload; raises ``ValueError``."""
        what = "set_deadline"
        require_exact_keys(payload, KEYS, what)
        extension = cls(
            read_uuid(payload, "dispatch_id", what),
            read_uuid(payload, "decision_id", what),
            read_time(payload, "old_deadline", what),
            read_time(payload, "new_deadline", what),
        )
        if extension.new_deadline <= extension.old_deadline:
            raise ValueError("the new deadline must be later than the one it replaces")
        return extension

    def fields(self) -> dict[str, str]:
        """What the control path carries besides the dispatch (section 7.4)."""
        return {
            "decision_id": self.decision_id,
            "old_deadline": format_time(self.old_deadline),
            "new_deadline": format_time(self.new_deadline),
        }

    def record(
        self,
        command_id: str,
        state: str,
        reason: str | None,
        received: BoundedInstant | None,
        at: datetime,
    ) -> dict[str, Any]:
        """The extension's record as first written."""
        return {
            "decision_id": self.decision_id,
            "dispatch_id": self.dispatch_id,
            "old_deadline": format_time(self.old_deadline),
            "new_deadline": format_time(self.new_deadline),
            "state": state,
            "reason": reason,
            "command_id": command_id,
            "received_at": format_time(at),
            "received": None if received is None else received.to_dict(),
            "prepare": None,
            "committed": None,
            "notice": None,
            "decided_at": format_time(at) if state in FINAL_STATES else None,
        }

    def same_as(self, record: Mapping[str, Any]) -> bool:
        """Whether *record* is this extension's (a copy under another command id)."""
        return (
            record.get("dispatch_id") == self.dispatch_id
            and record.get("old_deadline") == format_time(self.old_deadline)
            and record.get("new_deadline") == format_time(self.new_deadline)
        )


def receipt(command_id: str, record: Mapping[str, Any]) -> CommandReceipt:
    """``set_deadline``'s answer from the extension's record: ``applying`` while it prepares,
    then ``applied``, ``refused`` with its reason or ``not_propagated`` (its reason in the
    detail)."""
    state = str(record.get("state"))
    receipt_state = _RECEIPT_STATES.get(state, ReceiptState.APPLYING)
    reason = record.get("reason")
    detail = {
        "decision_id": record.get("decision_id"),
        "dispatch_id": record.get("dispatch_id"),
        "state": state,
        "reason": reason,
        "old_deadline": record.get("old_deadline"),
        "new_deadline": record.get("new_deadline"),
        "effective_deadline": (
            record.get("new_deadline") if state == APPLIED else record.get("old_deadline")
        ),
    }
    return CommandReceipt(
        command_id,
        LauncherCommandKind.SET_DEADLINE.value,
        receipt_state,
        str(reason or state) if receipt_state is ReceiptState.REFUSED else None,
        detail,
    )


def exchange(
    url: str,
    token: str,
    operation: str,
    extension: Extension,
    *,
    timeout: float = CONTROL_TIMEOUT_SECONDS,
    fault: str | None = None,
) -> dict[str, Any]:
    """One extension message over the control path; returns the exec service's answer or
    raises :class:`ControlError`. A *fault* (test profile) loses the message or its answer."""
    started = time.monotonic()

    def lost(what: str) -> ControlError:
        left = timeout - (time.monotonic() - started)
        if left > 0:
            time.sleep(left)
        return ControlError(f"the {what} was lost (the test profile's hold)")

    if fault == DROP:
        raise lost(operation)
    answer = control(
        url, token, operation, extension.dispatch_id, timeout=timeout, fields=extension.fields()
    )
    if fault == DROP_ANSWER:
        raise lost(f"answer to {operation}")
    return answer


def prepare_timeout(seconds_left: float | None) -> float | None:
    """The prepare's budget: the control timeout, capped by the time left before the fence;
    ``None`` when too little is left to try."""
    if seconds_left is None or seconds_left < MIN_PREPARE_SECONDS:
        return None
    return min(CONTROL_TIMEOUT_SECONDS, seconds_left)
