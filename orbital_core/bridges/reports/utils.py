"""Shared pieces of worker reporting: the bounds, capability tokens, bearer parsing, the
credential guard, the payload check the worker socket applies, and the slots its requests
in progress hold (R2 sections 6.4, 6.6, 6.7)."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import threading
from collections.abc import Hashable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Self

from orbital_core.bridges.models.event_class import DEFAULT_CONTROL_RESERVE, ReservePart
from orbital_core.bridges.models.event_kind import WORKER_KINDS, EventKind
from orbital_core.bridges.models.task_event import (
    DEFAULT_MAX_PAYLOAD,
    KIND_PAYLOAD_LIMITS,
    PayloadTooLargeError,
    payload_bytes,
    validate_payload,
)
from orbital_core.bridges.models.utils import sha256_hex
from orbital_core.bridges.utils import env_int

KIB = 1024
MIB = 1024 * KIB

TOKEN_BYTES = 32
"""A capability's random bytes (section 6.4), base64url without padding: 43 characters."""

TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")

TOKEN_CHARACTERS = 43
"""A token's length: 32 random bytes as base64url without padding (capabilities, and R1a's
exec and exec control tokens)."""

CREDENTIAL_MIN_CHARACTERS = 32
"""The shortest text the credential guard takes: every ORBITAL credential is at least 32
bytes (``SharedKey.MIN_BYTES``; tokens are 43 characters), so a shorter text is a
programming error, refused at registration rather than silently unchecked."""

_BASE64URL_RUN = re.compile(r"[A-Za-z0-9_-]{43,}")
_DIGEST_PATTERN = re.compile(r"[0-9a-f]{64}")

PROGRESS_EVENTS_PER_TASK = 500
"""Milestones per task (section 6.6)."""

OUTBOX_PROGRESS_SHARE = 4 * MIB
"""Progress not yet ingested, every task together (section 6.6): refused first."""

DRAIN_SECONDS = 10.0
"""How long requests admitted before the reporting cutoff have to finish (section 6.2)."""

ENVELOPE_BYTES = 512
"""Room for a stored event's envelope beside its payload: sequence, times, ids, names and
digest measure at most 403 bytes. A bound that must hold one event holds its payload bound
plus this."""

WORKER_REQUEST_BYTES = 256 * KIB
"""The worker socket's request limit: four times the largest payload bound accepted, so a
payload at its bound is framed even when sent in a longer JSON form."""

WORKER_CONNECTIONS = 8
"""The worker socket's requests in progress at once (section 6.6's 8 connections): one more
is refused at once with ``429 too_many_waiters``."""

REPLY_WAITS_PER_QUESTION = 2
"""The fetches that may wait at once for one question's reply (section 6.6)."""

OUTBOX_VARIABLE = "ORBITAL_EXECUTOR_OUTBOX_LIMIT"
DEFAULT_OUTBOX_LIMIT = 16 * MIB
DEFAULT_PROGRESS_RATE = 30
DEFAULT_PROGRESS_BURST = 10
DEFAULT_PROGRESS_PER_TASK = 2 * MIB
DEFAULT_MAX_WAITERS = 4

_EVENT_VARIABLES: tuple[tuple[str, str, int, int, int | None], ...] = (
    # field, variable, default, lowest, highest (None: no upper bound)
    (
        "max_payload",
        "ORBITAL_EVENT_MAX_PAYLOAD",
        DEFAULT_MAX_PAYLOAD,
        KIND_PAYLOAD_LIMITS[EventKind.SKILL_LOADED],
        WORKER_REQUEST_BYTES // 4,
    ),
    ("progress_rate", "ORBITAL_EVENT_PROGRESS_RATE", DEFAULT_PROGRESS_RATE, 1, None),
    (
        "progress_burst",
        "ORBITAL_EVENT_PROGRESS_BURST",
        DEFAULT_PROGRESS_BURST,
        1,
        PROGRESS_EVENTS_PER_TASK,
    ),
    ("progress_per_task", "ORBITAL_EVENT_PROGRESS_PER_TASK", DEFAULT_PROGRESS_PER_TASK, 1, None),
    ("control_reserve", "ORBITAL_EVENT_CONTROL_RESERVE", DEFAULT_CONTROL_RESERVE, 1, None),
    ("max_waiters", "ORBITAL_EVENT_MAX_WAITERS", DEFAULT_MAX_WAITERS, 1, WORKER_CONNECTIONS),
)


@dataclass(frozen=True, slots=True)
class EventBounds:
    """The ``ORBITAL_EVENT_*`` bounds host and executor share (section 6.6), so both accept
    the same values.

    * ``max_payload``: a worker event's payload, canonical JSON bytes.
    * ``progress_rate``, ``progress_burst``: milestones per minute per task, and at once.
    * ``progress_per_task``: milestone bytes per task.
    * ``control_reserve``: one task's control reserve; its parts scale in proportion.
    * ``max_waiters``: the gateway's event reads waiting per credential, and the worker
      socket's requests in progress per anchor (section 6.6).

    Each value has a range (``_EVENT_VARIABLES``), and two cross-checks make every bound
    reachable: the per-task progress bytes hold one milestone at the payload bound, and each
    part a worker kind draws on holds one event of that kind at its bound, both sized as
    delivered (:meth:`event_bytes`). Errors name the variable.
    """

    max_payload: int = DEFAULT_MAX_PAYLOAD
    progress_rate: int = DEFAULT_PROGRESS_RATE
    progress_burst: int = DEFAULT_PROGRESS_BURST
    progress_per_task: int = DEFAULT_PROGRESS_PER_TASK
    control_reserve: int = DEFAULT_CONTROL_RESERVE
    max_waiters: int = DEFAULT_MAX_WAITERS

    def __post_init__(self) -> None:
        for name, variable, _default, lowest, highest in _EVENT_VARIABLES:
            _check_range(getattr(self, name), variable, lowest, highest)
        milestone = self.event_bytes(EventKind.MILESTONE)
        if self.progress_per_task < milestone:
            raise ValueError(
                "ORBITAL_EVENT_PROGRESS_PER_TASK must hold one milestone at the payload bound: "
                f"at least {milestone} bytes, not {self.progress_per_task}"
            )
        for kind in sorted(WORKER_KINDS, key=lambda each: each.value):
            part = kind.part
            if part is None:
                continue
            needed = self.event_bytes(kind)
            if self.part_bytes(part) < needed:
                raise ValueError(
                    f"ORBITAL_EVENT_CONTROL_RESERVE is too small: its {part.value} part "
                    f"({self.part_bytes(part)} bytes) must hold one {kind.value} event "
                    f"at its bound ({needed} bytes)"
                )

    def part_bytes(self, part: ReservePart) -> int:
        """*part*'s size in this reserve: its default, scaled with the reserve."""
        return part.default_bytes * self.control_reserve // DEFAULT_CONTROL_RESERVE

    def event_bytes(self, kind: EventKind) -> int:
        """The largest *kind* event as delivered: its payload bound (its own, when below the
        general one) and the envelope's allowance."""
        own = KIND_PAYLOAD_LIMITS.get(kind, self.max_payload)
        return min(own, self.max_payload) + ENVELOPE_BYTES

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Self:
        """The bounds the environment sets; raises ``ValueError`` naming the variable."""
        return cls(**_event_values(env))


@dataclass(frozen=True, slots=True)
class ReportBounds(EventBounds):
    """The executor's reporting bounds: the shared ones, and ``outbox_limit`` (the outbox,
    every unfinished stream's reserve included; ``ORBITAL_EXECUTOR_OUTBOX_LIMIT``), at least
    the progress share and one control reserve (section 6.6)."""

    outbox_limit: int = DEFAULT_OUTBOX_LIMIT

    def __post_init__(self) -> None:
        EventBounds.__post_init__(self)
        _check_range(self.outbox_limit, OUTBOX_VARIABLE, 1, None)
        smallest = OUTBOX_PROGRESS_SHARE + self.control_reserve
        if self.outbox_limit < smallest:
            raise ValueError(
                f"{OUTBOX_VARIABLE} must hold the progress share and one control reserve: "
                f"at least {smallest} bytes, not {self.outbox_limit}"
            )

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Self:
        """The bounds the environment sets; raises ``ValueError`` naming the variable."""
        outbox_limit = env_int(env, OUTBOX_VARIABLE, DEFAULT_OUTBOX_LIMIT)
        return cls(**_event_values(env), outbox_limit=outbox_limit)


def _event_values(env: Mapping[str, str]) -> dict[str, int]:
    return {
        name: env_int(env, variable, default)
        for name, variable, default, _lowest, _highest in _EVENT_VARIABLES
    }


def _check_range(value: object, variable: str, lowest: int, highest: int | None) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{variable} must be an integer")
    if value < lowest or (highest is not None and value > highest):
        span = f"between {lowest} and {highest}" if highest is not None else f"at least {lowest}"
        raise ValueError(f"{variable} must be {span}, not {value}")


def new_capability() -> tuple[str, str]:
    """A fresh capability and its SHA-256: only the digest is ever stored (section 6.4)."""
    token = base64.urlsafe_b64encode(secrets.token_bytes(TOKEN_BYTES)).rstrip(b"=").decode()
    return token, token_digest(token)


def token_digest(token: str) -> str:
    return sha256_hex(token.encode("ascii"))


def read_bearer(header: str | None) -> str | None:
    """The capability an ``Authorization: Bearer`` header carries, or ``None`` when the header
    is absent or not a well-formed capability."""
    if header is None:
        return None
    scheme, _, token = header.partition(" ")
    if scheme != "Bearer" or not TOKEN_PATTERN.fullmatch(token):
        return None
    return token


class Slots:
    """Slots that requests in progress hold, at most :attr:`limit` at once for each key
    (section 6.6's limits; the key ``None`` for a single pool): taken when a request starts,
    given back when it ends, and refused at once, never queued, when all are held. A key no
    request holds is forgotten. Thread-safe."""

    __slots__ = ("_held", "_limit", "_lock")

    def __init__(self, limit: int) -> None:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("a slot limit must be an integer of at least 1")
        self._limit = limit
        self._held: dict[Hashable, int] = {}
        self._lock = threading.Lock()

    @property
    def limit(self) -> int:
        return self._limit

    def take(self, key: Hashable = None) -> bool:
        """Hold one of *key*'s slots; ``False``, and nothing held, when all are held."""
        with self._lock:
            held = self._held.get(key, 0)
            if held >= self._limit:
                return False
            self._held[key] = held + 1
            return True

    def give(self, key: Hashable = None) -> None:
        """Give back one of *key*'s slots, taken by :meth:`take`."""
        with self._lock:
            held = self._held.get(key, 0)
            if held < 1:
                raise RuntimeError("a slot was given back that no request held")
            if held == 1:
                del self._held[key]
            else:
                self._held[key] = held - 1

    def held(self, key: Hashable = None) -> int:
        """How many of *key*'s slots are held now."""
        with self._lock:
            return self._held.get(key, 0)


class CredentialGuard:
    """Whether a text carries a credential ORBITAL holds (R2 section 6.7): one question,
    answered yes or no only, never which credential or where, so no refusal, log line or
    exception built from its answer carries a secret or a part of the payload. Its entries
    are never shown.

    *texts* are matched as substrings: a key file's text (stripped and without ``=``
    padding, which a padded copy contains), the coordinator credential's text, a token
    while its holder has it raw. *digests* are the SHA-256 hex of 43-character tokens held
    only as digests: every 43-character window of every base64url run in the text is
    hashed and looked up. Exact text only: an encoded or split credential is outside the
    guard (section 13, K4: skill rules, this guard and logs without payloads together)."""

    __slots__ = ("_digests", "_texts")

    def __init__(self, texts: Iterable[str] = (), digests: Iterable[str] = ()) -> None:
        kept: dict[str, None] = {}
        for text in texts:
            entry = text.strip().rstrip("=")
            if len(entry) < CREDENTIAL_MIN_CHARACTERS:
                raise ValueError(
                    f"a guarded credential is at least {CREDENTIAL_MIN_CHARACTERS} characters"
                )
            kept[entry] = None
        found: set[bytes] = set()
        for digest in digests:
            if not _DIGEST_PATTERN.fullmatch(digest):
                raise ValueError("a guarded token digest is 64 lowercase hex characters")
            found.add(bytes.fromhex(digest))
        self._texts = tuple(kept)
        self._digests = frozenset(found)

    def __repr__(self) -> str:
        return "CredentialGuard(<redacted>)"

    def found_in(self, text: str) -> bool:
        """Whether *text* contains a guarded credential."""
        if any(entry in text for entry in self._texts):
            return True
        digests = self._digests
        if not digests:
            return False
        width = TOKEN_CHARACTERS
        for run in _BASE64URL_RUN.finditer(text):
            data = run.group().encode("ascii")
            for start in range(len(data) - width + 1):
                if hashlib.sha256(data[start : start + width]).digest() in digests:
                    return True
        return False

    def found_in_value(self, value: object) -> bool:
        """Whether a key or a string of the JSON *value* contains a guarded credential. A
        credential is base64url text, which JSON never escapes, and JSON's punctuation
        separates every key, string and literal, so a credential appears unchanged in the
        value's serialization and no two of its texts join into one."""
        return self.found_in(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def check_worker_payload(kind: EventKind, payload: object, bounds: EventBounds) -> dict[str, Any]:
    """*payload* checked as the worker socket takes it: a worker kind, its schema, its own
    bound and the configured general bound. Raises :class:`PayloadTooLargeError` (413) or
    ``ValueError`` (400)."""
    if kind not in WORKER_KINDS:
        raise ValueError(f"the worker socket does not take {kind.value} events")
    document = validate_payload(kind, payload)
    if payload_bytes(document) > bounds.max_payload:
        raise PayloadTooLargeError(
            f"a worker event's payload is at most {bounds.max_payload} bytes"
        )
    return document


def stored_document(
    task_id: str, event_id: str, kind: EventKind, payload: dict[str, Any]
) -> dict[str, Any]:
    """What the outbox keeps of a worker event: exactly what the worker sent."""
    return {"task_id": task_id, "event_id": event_id, "kind": kind.value, "payload": payload}
