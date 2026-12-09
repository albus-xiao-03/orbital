"""Commands the host sends to the executor on ``/x1/`` (R1a section 7.4)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.launcher_command import HostClockStamp
from orbital_core.bridges.models.utils import (
    check_uuid,
    is_epoch,
    read_enum,
    read_int,
    read_object,
    read_str,
    read_uuid,
    require_exact_keys,
    require_object,
)


class ExecutorCommandKind(StrEnum):
    """The executor's commands, idempotent by command id; R2 adds ``deliver_reply``.

    ``deadline_prepare`` and ``deadline_commit`` are the host's copies of an extension's two
    messages (section 6.6, D30: "the host sends the same over the executor link"), idempotent
    by the extension's decision id whichever path brings them first."""

    OPEN_TOOLS = "open_tools"
    FREEZE_TOOLS = "freeze_tools"
    TERMINATE_TOOLS = "terminate_tools"
    CLOSE_TOOLS = "close_tools"
    DEADLINE_PREPARE = "deadline_prepare"
    DEADLINE_COMMIT = "deadline_commit"
    DELIVER_REPLY = "deliver_reply"


@dataclass(frozen=True, slots=True)
class ExecutorCommand:
    """One instruction to the executor: id, sequence and the executor's epoch.

    ``open_tools`` carries the dispatch id, the exec token's digest and ``deadline_at``; the
    executor answers with a :class:`~orbital_core.bridges.models.launcher_command.CommandReceipt`.
    The executor's records are evidence only: matching sequences never prove that a command
    did not run (section 8.6).
    """

    command_id: str
    sequence: int
    epoch: str
    kind: ExecutorCommandKind
    payload: dict[str, Any]
    clock: HostClockStamp

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"command_id", "sequence", "epoch", "kind", "payload", "clock"}
    )

    def __post_init__(self) -> None:
        check_uuid(self.command_id, "command_id")
        seq = self.sequence
        if isinstance(seq, bool) or not isinstance(seq, int) or seq < 1:
            raise ValueError("sequence must be a positive integer")
        if not is_epoch(self.epoch):
            raise ValueError("epoch must be an authorization epoch")
        if not isinstance(self.kind, ExecutorCommandKind):
            raise ValueError("kind must be an ExecutorCommandKind")
        if not isinstance(self.payload, dict):
            raise ValueError("payload must be a JSON object")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "command_id": self.command_id,
            "sequence": self.sequence,
            "epoch": self.epoch,
            "kind": self.kind.value,
            "payload": self.payload,
            "clock": self.clock.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the envelope; the payload is the command kind's to parse."""
        what = "command"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            read_uuid(document, "command_id", what),
            read_int(document, "sequence", what),
            read_str(document, "epoch", what),
            read_enum(document, "kind", ExecutorCommandKind, what),
            dict(read_object(document, "payload", what)),
            HostClockStamp.from_dict(read_object(document, "clock", what)),
        )
