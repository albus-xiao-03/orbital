"""The relay's board of Codex server requests (plan R3 7.1, 7.2).

Every server request the app-server sends, on the relay's own link or on a TUI upstream the
proxy holds, is an *occurrence*: its connection's incarnation and its position in that
connection's message sequence (:class:`~orbital_core.codex.app_server_link.ServerRequest`).
The board records each one in the relay's store as it arrives (ids and the digest of its
parameters, never their text) and keeps the pending ones, with their parameters, in memory
only, for the structured path to show; the TUI never sees one (the proxy withholds them).

Everything is kept per connection (R3 7.2):

- A ``serverRequest/resolved`` resolves the pending occurrences with its request id on the
  connection it arrived on, and no other. The resolution says who answered: the relay
  (``answered``); the relay, on a twin of it on another connection (``answered_elsewhere``);
  nobody the relay knows, after an interrupt of its turn that was not refused (``interrupted``);
  or nobody the relay knows (``answered_by_unknown_client``, raised as an alert: R3 7.2, K10).
- A request id seen again on one connection (an identical successor, or any reuse of the id)
  supersedes the earlier occurrence if that is still pending: an answer bound to the earlier
  one would reach the later (``stale_request``; R3 7.2, 12.5).
- *Twins* are pending occurrences of one request on different connections: the same method,
  thread, turn, item, ``approvalId`` and digest. The board presents them as one entry; once the
  relay has answered one, the others are ``answered_elsewhere`` and take no second answer (the
  first answer wins, R3 7.2).
- A connection that ends ends its pending occurrences; ``turn/completed`` ends whatever of
  that turn is still pending; a relay restart ends every occurrence of its earlier life.

Only approvals and input requests are answerable through the structured path (R3 7.2);
``attestation/generate`` arrives already declined; any other server request is shown as
waiting but not answerable. The pending set has a *version*, which moves whenever the set or
an entry changes; an overlay answer carries the version it was shown with (``stale_pending``,
R3 7.2). The board's lock is the guard's: an answer is checked, recorded and sent while no
arrival can change the board.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from orbital_core.bridges.models.utils import format_time, utc_now
from orbital_core.codex.app_server_link import (
    RELAY_CONNECTION,
    ServerRequest,
    is_request_id,
    request_id_text,
)
from orbital_core.codex.relay_store import (
    OccurrenceRecord,
    RecordExistsError,
    RelayStore,
    RelayStoreError,
)

LOG = logging.getLogger(__name__)

ANSWERABLE_METHODS = frozenset(
    {
        "item/commandExecution/requestApproval",
        "item/fileChange/requestApproval",
        "item/permissions/requestApproval",
        "item/tool/requestUserInput",
        "mcpServer/elicitation/request",
        "applyPatchApproval",
        "execCommandApproval",
    }
)

# An occurrence's states (relay_store.OccurrenceRecord)
PENDING = "pending"
RESOLVED = "resolved"
SUPERSEDED = "superseded"
ENDED = "ended"
# Its resolutions: how a resolved one was answered...
ANSWERED = "answered"
ANSWERED_ELSEWHERE = "answered_elsewhere"
ANSWERED_BY_UNKNOWN_CLIENT = "answered_by_unknown_client"
DECLINED = "declined"
INTERRUPTED = "interrupted"
# ... and why a superseded or ended one stopped being pending
SUCCESSOR = "successor"
CONNECTION_ENDED = "connection_ended"
TURN_COMPLETED = "turn_completed"
RELAY_RESTARTED = "relay_restarted"

MAX_INTERRUPTS = 1024

TwinKey = tuple[str, str | None, str | None, str | None, str | None, str]


@dataclass(slots=True)
class PendingRequest:
    """A pending occurrence: what the app is shown and answers. *recorded* is ``False`` when
    the store could not record it (no answer can then be recorded first, so none is taken);
    *answered_elsewhere_by* names the twin the relay answered."""

    request: ServerRequest
    answerable: bool
    recorded: bool = True
    answered_elsewhere_by: str | None = None

    @property
    def occurrence_id(self) -> str:
        return self.request.occurrence_id

    @property
    def twin_key(self) -> TwinKey:
        r = self.request
        return (r.method, r.thread_id, r.turn_id, r.item_id, r.approval_id, r.params_digest)

    def to_dict(self) -> dict[str, Any]:
        """The app's view, parameters included (they never reach the store or a log)."""
        r = self.request
        return {
            "occurrence_id": r.occurrence_id,
            "connection": r.connection,
            "connection_incarnation": r.incarnation,
            "sequence": r.sequence,
            "request_id": r.request_id,
            "method": r.method,
            "codex_thread_id": r.thread_id,
            "turn_id": r.turn_id,
            "item_id": r.item_id,
            "approval_id": r.approval_id,
            "params_digest": r.params_digest,
            "params": dict(r.params),
            "answerable": self.answerable and self.recorded,
            "recorded": self.recorded,
            "answered_elsewhere_by": self.answered_elsewhere_by,
            "seen_at": format_time(r.seen_at),
        }


class ServerRequestBoard:
    """The board; :meth:`add` and :meth:`on_notification` are called from the connections'
    reader threads, :meth:`view` and :meth:`wait` from the structured path."""

    def __init__(
        self,
        store: RelayStore,
        *,
        clock: Callable[[], datetime] = utc_now,
        on_alert: Callable[[OccurrenceRecord], None] | None = None,
    ) -> None:
        self._store = store
        self._clock = clock
        self._on_alert = on_alert
        self.lock = threading.RLock()
        self._changed = threading.Condition(self.lock)
        self._pending: dict[str, PendingRequest] = {}
        # The interrupts reported per (thread, turn) and not withdrawn, the oldest turn first
        self._interrupts: dict[tuple[str, str], int] = {}
        self._version = 0

    # --- connections -----------------------------------------------------------------------

    def end_previous_lives(self) -> int:
        """At the relay's start: end every occurrence and connection its earlier life left
        pending (their connections are gone); the number of occurrences ended."""
        now = self._clock()
        ended = 0
        with self.lock, self._store.transaction():
            for record in self._store.occurrences(state=PENDING, limit=1_000_000):
                ended += self._store.resolve_occurrence(
                    record.occurrence_id, ENDED, RELAY_RESTARTED, now
                )
            for incarnation in self._store.unended_incarnations():
                self._store.end_incarnation(incarnation, now)
        return ended

    def begin_connection(
        self, incarnation: str, kind: str, relay_epoch: str, pid: int | None
    ) -> None:
        """Record a connection before any message can arrive on it."""
        self._store.begin_incarnation(incarnation, relay_epoch, pid, self._clock(), kind=kind)

    def end_connection(self, incarnation: str) -> list[str]:
        """The connection ended: its pending occurrences end with it; their ids."""
        now = self._clock()
        with self.lock:
            ending = [p for p in self._pending.values() if p.request.incarnation == incarnation]
            for pending in ending:
                self._finish(pending, ENDED, CONNECTION_ENDED, now)
            try:
                self._store.end_incarnation(incarnation, now)
            except RelayStoreError:
                LOG.exception("cannot record the end of connection %s", incarnation)
            if ending:
                self._bump()
        return [p.occurrence_id for p in ending]

    # --- arrivals --------------------------------------------------------------------------

    def add(self, request: ServerRequest) -> PendingRequest | None:
        """Record a server request as it arrives; the pending entry (``None`` for one the
        relay declined at once)."""
        now = self._clock()
        answerable = request.method in ANSWERABLE_METHODS and not request.declined
        with self.lock:
            for earlier in list(self._pending.values()):
                if (
                    earlier.request.incarnation == request.incarnation
                    and earlier.request.request_key == request.request_key
                ):
                    self._finish(earlier, SUPERSEDED, SUCCESSOR, now)
            if request.declined:
                record = _record(request, answerable, RESOLVED, DECLINED, now)
            else:
                record = _record(request, answerable, PENDING, None, None)
            recorded = True
            try:
                self._store.insert_occurrence(record)
            except (RelayStoreError, RecordExistsError):
                LOG.exception("cannot record server request %s", request.occurrence_id)
                recorded = False
            if request.declined:
                self._bump()
                return None
            pending = PendingRequest(request, answerable, recorded)
            self._pending[request.occurrence_id] = pending
            self._bump()
            LOG.info(
                "server request %s %s on %s (%s)",
                request.request_key,
                request.method,
                request.occurrence_id,
                "answerable" if answerable else "not answerable here",
            )
            return pending

    def on_notification(
        self, incarnation: str, sequence: int, method: str, params: Mapping[str, Any]
    ) -> None:
        """Take what concerns the board from a connection's notifications."""
        if method == "serverRequest/resolved":
            self.resolved(incarnation, params)
        elif method == "turn/completed":
            turn = params.get("turn")
            thread_id = params.get("threadId")
            turn_id = turn.get("id") if isinstance(turn, dict) else None
            if isinstance(thread_id, str) and isinstance(turn_id, str):
                self.turn_completed(thread_id, turn_id)

    def resolved(self, incarnation: str, params: Mapping[str, Any]) -> list[OccurrenceRecord]:
        """A ``serverRequest/resolved`` on *incarnation*: resolve its pending occurrences with
        that request id (and thread); the records the store holds as resolved. Every
        occurrence that leaves the board moves the version, recorded or not, and one a client
        the relay does not know resolved raises the alert either way."""
        request_id = params.get("requestId")
        thread_id = params.get("threadId")
        if not is_request_id(request_id):
            return []
        key = request_id_text(request_id)
        now = self._clock()
        done: list[OccurrenceRecord] = []
        unknown: list[OccurrenceRecord] = []
        removed = False
        with self.lock:
            for pending in list(self._pending.values()):
                r = pending.request
                if r.incarnation != incarnation or r.request_key != key:
                    continue
                if isinstance(thread_id, str) and r.thread_id not in (None, thread_id):
                    continue
                resolution = self._resolution(pending)
                record = self._finish(pending, RESOLVED, resolution, now)
                removed = True
                if record is not None:
                    done.append(record)
                if resolution == ANSWERED_BY_UNKNOWN_CLIENT:
                    # Resolved all the same when the store does not hold it
                    unknown.append(
                        record or _record(r, pending.answerable, RESOLVED, resolution, now)
                    )
            if removed:
                self._bump()
        for record in unknown:
            LOG.warning(
                "server request %s on %s was answered by a client the relay does not know",
                record.request_id,
                record.occurrence_id,
            )
            if self._on_alert is not None:
                self._on_alert(record)
        return done

    def turn_completed(self, thread_id: str, turn_id: str) -> list[str]:
        """A turn completed: what of it is still pending, on any connection, ends."""
        now = self._clock()
        with self.lock:
            ending = [
                p
                for p in self._pending.values()
                if p.request.thread_id == thread_id and p.request.turn_id == turn_id
            ]
            for pending in ending:
                self._finish(pending, ENDED, TURN_COMPLETED, now)
            self._interrupts.pop((thread_id, turn_id), None)
            if ending:
                self._bump()
        return [p.occurrence_id for p in ending]

    def interrupt_requested(self, thread_id: str, turn_id: str) -> None:
        """An interrupt of the turn is about to be sent (from the structured path, or the TUI
        through the proxy): a resolution that follows is the interrupt's, until the turn
        completes or every interrupt of it so reported is withdrawn."""
        with self.lock:
            key = (thread_id, turn_id)
            self._interrupts[key] = self._interrupts.get(key, 0) + 1
            while len(self._interrupts) > MAX_INTERRUPTS:
                del self._interrupts[next(iter(self._interrupts))]

    def interrupt_withdrawn(self, thread_id: str, turn_id: str) -> None:
        """An interrupt :meth:`interrupt_requested` reported did not happen: the app-server
        refused it, or nothing was sent. The turn's mark goes with its last interrupt."""
        with self.lock:
            key = (thread_id, turn_id)
            count = self._interrupts.get(key, 0)
            if count > 1:
                self._interrupts[key] = count - 1
            else:
                self._interrupts.pop(key, None)

    # --- the guard's side ------------------------------------------------------------------

    def pending(self, occurrence_id: str) -> PendingRequest | None:
        with self.lock:
            return self._pending.get(occurrence_id)

    def twins(self, pending: PendingRequest) -> list[PendingRequest]:
        """The pending twins of *pending* on other connections."""
        with self.lock:
            key = pending.twin_key
            return [
                p
                for p in self._pending.values()
                if p.twin_key == key and p.request.incarnation != pending.request.incarnation
            ]

    def answered(self, pending: PendingRequest) -> None:
        """The relay sent an answer to *pending*: its twins take no second answer."""
        with self.lock:
            for twin in self.twins(pending):
                twin.answered_elsewhere_by = pending.occurrence_id
            self._bump()

    # --- reads -----------------------------------------------------------------------------

    @property
    def version(self) -> int:
        with self.lock:
            return self._version

    def view(self) -> dict[str, Any]:
        """The pending set: its version and one entry per request, twins grouped (the relay's
        own connection's occurrence first, since the relay answers there when it can)."""
        with self.lock:
            groups: dict[TwinKey, list[PendingRequest]] = {}
            for pending in self._pending.values():
                groups.setdefault(pending.twin_key, []).append(pending)
            requests = []
            for members in groups.values():
                members.sort(key=lambda p: p.request.connection != RELAY_CONNECTION)
                entry = members[0].to_dict()
                entry["twins"] = [m.to_dict() for m in members[1:]]
                requests.append(entry)
            return {"version": self._version, "requests": requests}

    def wait(self, version: int, timeout_seconds: float) -> dict[str, Any]:
        """The pending set once its version differs from *version*, or after the timeout."""
        deadline = time.monotonic() + max(0.0, timeout_seconds)
        with self._changed:
            while self._version == version:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._changed.wait(remaining)
            return self.view()

    # --- internals -------------------------------------------------------------------------

    def _resolution(self, pending: PendingRequest) -> str:
        try:
            own = self._store.answer(occurrence_id=pending.occurrence_id)
        except RelayStoreError:
            own = None
        if own is not None:
            return ANSWERED
        if pending.answered_elsewhere_by is not None:
            return ANSWERED_ELSEWHERE
        r = pending.request
        if r.thread_id is not None and (r.thread_id, r.turn_id or "") in self._interrupts:
            return INTERRUPTED
        return ANSWERED_BY_UNKNOWN_CLIENT

    def _finish(
        self, pending: PendingRequest, state: str, resolution: str, at: datetime
    ) -> OccurrenceRecord | None:
        self._pending.pop(pending.occurrence_id, None)
        if not pending.recorded:
            return None
        try:
            self._store.resolve_occurrence(pending.occurrence_id, state, resolution, at)
            return self._store.occurrence(pending.occurrence_id)
        except RelayStoreError:
            LOG.exception("cannot record how %s ended", pending.occurrence_id)
            return None

    def _bump(self) -> None:
        self._version += 1
        self._changed.notify_all()


def _record(
    request: ServerRequest,
    answerable: bool,
    state: str,
    resolution: str | None,
    resolved_at: datetime | None,
) -> OccurrenceRecord:
    """The store's record of *request*, in *state*."""
    return OccurrenceRecord(
        occurrence_id=request.occurrence_id,
        connection_incarnation=request.incarnation,
        sequence=request.sequence,
        request_id=request.request_key,
        method=request.method,
        codex_thread_id=request.thread_id,
        turn_id=request.turn_id,
        item_id=request.item_id,
        approval_id=request.approval_id,
        params_digest=request.params_digest,
        answerable=answerable,
        seen_at=request.seen_at,
        state=state,
        resolved_at=resolved_at,
        resolution=resolution,
    )
