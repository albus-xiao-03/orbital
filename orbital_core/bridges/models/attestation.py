"""Thread C's attestation of one mutating command, and the content it binds (OD-8, §7.5)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.utils import (
    canonical_json,
    check_time,
    check_uuid,
    format_time,
    is_sha256,
    optional_time,
    read_enum,
    read_list,
    read_object,
    read_optional_sha256,
    read_optional_time,
    read_optional_uuid,
    read_sha256,
    read_str,
    read_text,
    read_time,
    read_uuid,
    require_exact_keys,
    require_object,
    sha256_hex,
)

CONTENT_VERSION = 1
PROGRAM = "orbital-bridge"
# Options that change only how the CLI waits, reads or resends: never part of the content.
EXCLUDED_VALUE_OPTIONS = frozenset({"--max-wait"})
EXCLUDED_FLAGS = frozenset({"--wait", "--heredoc", "--resend"})
# Options that take no value. Any other ``--name`` takes the next token as its value.
# ``--no-worker-reports`` (R2) is part of the content: it changes what the task may do.
VALUELESS_OPTIONS = EXCLUDED_FLAGS | {"--print-delimiter", "--no-worker-reports"}
SUBCOMMANDS: Mapping[str, frozenset[str]] = {
    "propose": frozenset({"create", "switch", "status", "withdraw"}),
}
# R2 adds ``reply`` (R2 section 6.3): a reply to a worker's question acts for thread C.
MUTATING_OPERATIONS = frozenset(
    {"delegate", "propose create", "propose switch", "propose withdraw", "reply"}
)
MAX_VALIDITY = timedelta(hours=1)
VALIDITY_AFTER_OUTPUT = timedelta(seconds=10)


@dataclass(frozen=True, slots=True)
class AttestedContent:
    """The content an attestation binds, independent of how the command was spelled.

    Built from the tokens of the command line after ``orbital-bridge`` (:meth:`from_argv`):
    the operation (``delegate``, ``propose create``, ...), its positional arguments, every
    option except ``--max-wait``, ``--wait``, ``--heredoc`` and ``--resend`` (``--x=v`` and
    ``--x v`` alike), and the SHA-256 of the body bytes after the ``--heredoc`` rule. The
    rule needs no list of the CLI's options, so options later releases add, and
    ``--session`` and ``--revision``, are covered without a change here. The relay builds it
    from thread C's command item, the CLI from its own argv and input, and the host compares
    :meth:`digest` with the attestation's.
    """

    operation: str
    arguments: tuple[str, ...]
    options: tuple[tuple[str, str | bool], ...]
    body_sha256: str | None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"version", "operation", "arguments", "options", "body_sha256"}
    )

    def __post_init__(self) -> None:
        if not isinstance(self.operation, str) or not self.operation:
            raise ValueError("operation must be a non-empty string")
        if not isinstance(self.arguments, tuple) or not all(
            isinstance(item, str) for item in self.arguments
        ):
            raise ValueError("arguments must be a tuple of strings")
        names = [name for name, _ in self.options]
        if names != sorted(set(names)):
            raise ValueError("options must be sorted and unique")
        for name, value in self.options:
            if not name.startswith("--") or name in EXCLUDED_VALUE_OPTIONS | EXCLUDED_FLAGS:
                raise ValueError(f"option {name!r} is not part of attested content")
            if not isinstance(value, str) and value is not True:
                raise ValueError(f"option {name!r} must have a string value or be a flag")
        if self.body_sha256 is not None and not is_sha256(self.body_sha256):
            raise ValueError("body_sha256 must be a SHA-256 digest or None")

    @property
    def is_mutating(self) -> bool:
        """``True`` for the commands that act for thread C and need an attestation."""
        return self.operation in MUTATING_OPERATIONS

    def option(self, name: str) -> str | bool | None:
        """The value of option *name* (``True`` for a flag), or ``None`` if absent."""
        for key, value in self.options:
            if key == name:
                return value
        return None

    def to_dict(self) -> dict[str, Any]:
        """Wire form; the CLI sends it with a v2 request."""
        return {
            "version": CONTENT_VERSION,
            "operation": self.operation,
            "arguments": list(self.arguments),
            "options": dict(self.options),
            "body_sha256": self.body_sha256,
        }

    def digest(self) -> str:
        """SHA-256 over the canonical JSON of :meth:`to_dict`."""
        return sha256_hex(canonical_json(self.to_dict()))

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "attested"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        if document["version"] != CONTENT_VERSION:
            raise ValueError(f"attested content version {document['version']!r} is unknown")
        options = read_object(document, "options", what)
        return cls(
            read_str(document, "operation", what),
            tuple(read_list(document, "arguments", what)),
            tuple(sorted(options.items())),
            read_optional_sha256(document, "body_sha256", what),
        )

    @classmethod
    def from_argv(cls, argv: Sequence[str], body: bytes | None) -> Self:
        """Build the content from the tokens after ``orbital-bridge`` and the body bytes.

        Raises ``ValueError`` for a token sequence that is not a plain command: no
        operation, an unknown subcommand, a short option, a repeated option or an option
        without its value.
        """
        tokens = list(argv)
        if not tokens or tokens[0].startswith("-"):
            raise ValueError("the command names no operation")
        operation = tokens.pop(0)
        if operation in SUBCOMMANDS:
            if not tokens or tokens[0] not in SUBCOMMANDS[operation]:
                raise ValueError(f"{operation} needs one of {sorted(SUBCOMMANDS[operation])}")
            operation = f"{operation} {tokens.pop(0)}"
        arguments: list[str] = []
        options: dict[str, str | bool] = {}
        seen: set[str] = set()
        while tokens:
            word = tokens.pop(0)
            if word == "-" or not word.startswith("-"):
                arguments.append(word)
                continue
            if not word.startswith("--") or word == "--":
                raise ValueError(f"{word!r}: only long options are part of the attested form")
            name, sep, inline = word.partition("=")
            if name in seen:
                raise ValueError(f"option {name} is given twice")
            seen.add(name)
            value: str | bool
            if name in VALUELESS_OPTIONS:
                if sep:
                    raise ValueError(f"option {name} takes no value")
                value = True
            elif sep:
                value = inline
            elif not tokens or tokens[0].startswith("-"):
                raise ValueError(f"option {name} has no value")
            else:
                value = tokens.pop(0)
            if name not in EXCLUDED_VALUE_OPTIONS and name not in EXCLUDED_FLAGS:
                options[name] = value
        digest = None if body is None else sha256_hex(body)
        return cls(operation, tuple(arguments), tuple(sorted(options.items())), digest)


def apply_heredoc_rule(data: bytes) -> bytes:
    """Remove exactly the one newline a here-document adds before its delimiter."""
    return data[:-1] if data.endswith(b"\n") else data


class AttestationState(StrEnum):
    """``unconsumed`` until the host's intake consumes it; ``expired`` past its validity."""

    UNCONSUMED = "unconsumed"
    CONSUMED = "consumed"
    EXPIRED = "expired"


@dataclass(frozen=True, slots=True)
class Attestation:
    """The relay's record of one mutating command thread C's model emitted.

    Valid from the command item's start until thread C's next request carrying the call's
    output (the item's completion) plus 10 s, and never longer than an hour; validity is
    checked only at the host's intake, which consumes it once and binds it to the request id
    (a later deferral runs from the stored authorization).
    """

    attestation_id: str
    codex_thread_id: str
    turn_id: str
    item_id: str
    connection_incarnation: str
    operation: str
    content_digest: str
    observed_at: datetime
    valid_until: datetime
    state: AttestationState = AttestationState.UNCONSUMED
    completed_at: datetime | None = None
    consumed_by: str | None = None
    consumed_at: datetime | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "attestation_id",
            "codex_thread_id",
            "turn_id",
            "item_id",
            "connection_incarnation",
            "operation",
            "content_digest",
            "observed_at",
            "valid_until",
            "state",
            "completed_at",
            "consumed_by",
            "consumed_at",
        }
    )

    def __post_init__(self) -> None:
        check_uuid(self.attestation_id, "attestation_id")
        check_uuid(self.codex_thread_id, "codex_thread_id")
        check_uuid(self.connection_incarnation, "connection_incarnation")
        for name in ("turn_id", "item_id", "operation"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-blank string")
        if not is_sha256(self.content_digest):
            raise ValueError("content_digest must be a SHA-256 digest")
        check_time(self.observed_at, "observed_at")
        check_time(self.valid_until, "valid_until")
        if self.valid_until > self.observed_at + MAX_VALIDITY:
            raise ValueError("an attestation is valid for at most an hour")
        if not isinstance(self.state, AttestationState):
            raise ValueError("state must be an AttestationState")
        check_time(self.completed_at, "completed_at", optional=True)
        check_uuid(self.consumed_by, "consumed_by", optional=True)
        check_time(self.consumed_at, "consumed_at", optional=True)
        consumed = self.state is AttestationState.CONSUMED
        if consumed != (self.consumed_by is not None) or consumed != (self.consumed_at is not None):
            raise ValueError("consumed_by and consumed_at are set exactly when consumed")

    @classmethod
    def observed(
        cls,
        attestation_id: str,
        thread_id: str,
        turn_id: str,
        item_id: str,
        incarnation: str,
        content: AttestedContent,
        at: datetime,
    ) -> Self:
        """A fresh attestation for a command item that started at *at*."""
        return cls(
            attestation_id,
            thread_id,
            turn_id,
            item_id,
            incarnation,
            content.operation,
            content.digest(),
            at,
            at + MAX_VALIDITY,
        )

    def valid_at(self, moment: datetime) -> bool:
        """``True`` if it is unconsumed and *moment* is within its validity."""
        return self.state is AttestationState.UNCONSUMED and moment <= self.valid_until

    def completed(self, at: datetime) -> Self:
        """The command's output went back to the model at *at*: valid 10 s more at most."""
        until = min(self.valid_until, max(self.observed_at, at + VALIDITY_AFTER_OUTPUT))
        return replace(self, completed_at=at, valid_until=until)

    def consumed(self, request_id: str, at: datetime) -> Self:
        """Consumed once, by *request_id*."""
        return replace(
            self, state=AttestationState.CONSUMED, consumed_by=request_id, consumed_at=at
        )

    def to_dict(self) -> dict[str, Any]:
        """Wire and ledger form."""
        return {
            "attestation_id": self.attestation_id,
            "codex_thread_id": self.codex_thread_id,
            "turn_id": self.turn_id,
            "item_id": self.item_id,
            "connection_incarnation": self.connection_incarnation,
            "operation": self.operation,
            "content_digest": self.content_digest,
            "observed_at": format_time(self.observed_at),
            "valid_until": format_time(self.valid_until),
            "state": self.state.value,
            "completed_at": optional_time(self.completed_at),
            "consumed_by": self.consumed_by,
            "consumed_at": optional_time(self.consumed_at),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "attestation"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            attestation_id=read_uuid(document, "attestation_id", what),
            codex_thread_id=read_uuid(document, "codex_thread_id", what),
            turn_id=read_text(document, "turn_id", what),
            item_id=read_text(document, "item_id", what),
            connection_incarnation=read_uuid(document, "connection_incarnation", what),
            operation=read_text(document, "operation", what),
            content_digest=read_sha256(document, "content_digest", what),
            observed_at=read_time(document, "observed_at", what),
            valid_until=read_time(document, "valid_until", what),
            state=read_enum(document, "state", AttestationState, what),
            completed_at=read_optional_time(document, "completed_at", what),
            consumed_by=read_optional_uuid(document, "consumed_by", what),
            consumed_at=read_optional_time(document, "consumed_at", what),
        )
