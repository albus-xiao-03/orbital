"""The host service's link to the executor (``/x1/``, executor key; plan R1a section 7.4).

R2 (section 6.2): the executor's control events are read by :class:`StateStream`, a thread with a
link client of its own long-polling ``GET /x1/state`` from the host's cursor; ``progress_relay.py``
reads the progress stream the same way (:class:`ExecutorStream`). A reply's ``deliver_reply``
(section 7.2) is recorded in the transaction that accepts the reply (:meth:`ExecutorLink.record`)
and sent once it has committed (:meth:`ExecutorLink.resend`); the executor's own receipt for a
reply is read with :meth:`ExecutorLink.reply_receipt`.

Capacity reservations (sections 6.6 and 7.2): ``reserve_capacity`` and ``cancel_reservation`` are
recorded and sent like every command, and their receipts read against the reservation they
carried (:class:`ReservationAnswer`); the executor's record of one is read by its id
(:meth:`ExecutorLink.reservation`). Every command answer and every reservation read states the
outbox's free capacity, which the link keeps (:attr:`ExecutorLink.outbox`).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Protocol, Self
from urllib.parse import urlencode

from orbital_core.bridges.models.event_class import EventClass
from orbital_core.bridges.models.event_page import MAX_PAGE_EVENTS, MAX_WAIT_SECONDS
from orbital_core.bridges.models.executor_command import (
    EXECUTOR_RESERVATIONS_PATH,
    CapacityReservation,
    DeliverReply,
    ExecutorCommand,
    ExecutorCommandKind,
    ExecutorReservation,
    ReservationRefusal,
    ReservationState,
)
from orbital_core.bridges.models.launcher_command import (
    CommandReceipt,
    HostClockStamp,
    ReceiptState,
)
from orbital_core.bridges.models.reply_receipt import EXECUTOR_REPLIES_PATH, ExecutorReplyReceipt
from orbital_core.bridges.models.utils import (
    format_time,
    new_id,
    read_int,
    require_exact_keys,
    utc_now,
)
from orbital_core.bridges.utils import (
    EXECUTOR_COMMANDS_PATH,
    EXECUTOR_PREFIX,
    EXECUTOR_STATE_PATH,
    join_path,
)
from orbital_core.host.authority_store import AuthorityStore
from orbital_core.host.launcher_link import CheckedLink
from orbital_core.host.utils import HostClock, LinkClient, LinkError, LinkFacts

LOG = logging.getLogger(__name__)

STREAM_RETRY_SECONDS = 1.0
"""The pause after a failed read of an executor stream before the next one."""

_RESERVATION_KINDS = frozenset(
    {ExecutorCommandKind.RESERVE_CAPACITY.value, ExecutorCommandKind.CANCEL_RESERVATION.value}
)
_ROW_REFUSALS = frozenset(
    {
        ReservationRefusal.RESERVATION_CONFLICT.value,
        ReservationRefusal.RESERVATION_CANCELLED.value,
        ReservationRefusal.RESERVATION_BOUND.value,
    }
)
"""The reservation refusals whose detail is the executor's row (R2 section 7.2)."""


@dataclass(frozen=True, slots=True)
class OutboxReading:
    """The executor outbox's free capacity as one answer stated it (R2 sections 6.6 and 7.2):
    ``free`` in bytes, ``None`` when the executor could not read its record; the executor's
    epoch the answer came from, and when the host received it. It guides when the host asks;
    the executor's own count decides each grant."""

    free: int | None
    epoch: str | None
    at: datetime

    def to_dict(self) -> dict[str, Any]:
        """The reading as the host shows it."""
        return {"free": self.free, "epoch": self.epoch, "at": format_time(self.at)}


@dataclass(frozen=True, slots=True)
class ReservationAnswer:
    """The executor's receipt for ``reserve_capacity`` or ``cancel_reservation``, read against
    the reservation the command carried (R2 sections 6.6 and 7.2).

    ``reservation`` is the executor's row when the receipt names one: an applied answer's (the
    reservation as stored, which a repeated request may find ``bound`` or ``released``), and a
    ``reservation_conflict``, ``reservation_cancelled`` or ``reservation_bound`` refusal's.
    ``outbox_free`` and ``needed`` are an ``outbox_capacity`` refusal's (``needed``: the
    reserve as the executor counts it). Any other receipt (``invalid_payload``,
    ``epoch_superseded``, ...) carries neither."""

    receipt: CommandReceipt
    reservation: ExecutorReservation | None = None
    outbox_free: int | None = None
    needed: int | None = None

    @property
    def state(self) -> ReservationState | None:
        """The reservation's state at the executor, when the answer names its row."""
        return None if self.reservation is None else self.reservation.state

    @classmethod
    def from_receipt(cls, receipt: CommandReceipt, sent: CapacityReservation) -> Self:
        """Read *receipt*, the answer to a reservation command that carried *sent*. Raises
        ``ValueError`` for a receipt of another kind of command, a detail that is not the
        receipt's, or a row of another reservation; a row with other bound fields than *sent*
        only for a conflict, and with the same ones for every other answer."""
        if receipt.kind not in _RESERVATION_KINDS:
            raise ValueError(f"a receipt for {receipt.kind} is not a reservation's")
        what = "reservation receipt"
        detail = receipt.detail
        refused = receipt.state is ReceiptState.REFUSED
        if receipt.state is ReceiptState.APPLIED or (refused and receipt.reason in _ROW_REFUSALS):
            require_exact_keys(detail, frozenset({"reservation"}), what)
            row = ExecutorReservation.from_dict(detail["reservation"], f"{what}.reservation")
            if row.reservation.reservation_id != sent.reservation_id:
                raise ValueError("the executor answered for another reservation")
            conflict = receipt.reason == ReservationRefusal.RESERVATION_CONFLICT.value
            if (row.reservation == sent) == conflict:
                raise ValueError(
                    "only a conflict names other bound fields than the command carried"
                )
            return cls(receipt, reservation=row)
        if refused and receipt.reason == ReservationRefusal.OUTBOX_CAPACITY.value:
            require_exact_keys(detail, frozenset({"outbox_free", "needed"}), what)
            free = read_int(detail, "outbox_free", what)
            needed = read_int(detail, "needed", what)
            if free < 0 or needed < 1:
                raise ValueError(f"{what}: outbox_free and needed must be sizes")
            return cls(receipt, outbox_free=free, needed=needed)
        return cls(receipt)


class ExecutorLink(CheckedLink):
    """Hello, lease, the tool commands, the capacity reservations and the executor's state
    (its outbox's free capacity included), as the host keeps them.

    Every command is recorded with the link's next sequence number and the executor's epoch
    before it is sent (intent before effect, section 8.6); a lost answer is asked for by the
    command's id before anything else is sent. A command carries token digests only, never a
    token. Its record is evidence only (section 8.6: a restored executor store can show an
    earlier sequence although a later command ran), so its hello is checked only for a
    command the host has no record of (row 6).
    """

    RECORD_CHECKED = False

    def __init__(self, client: LinkClient, clock: HostClock, store: AuthorityStore) -> None:
        super().__init__("executor", EXECUTOR_PREFIX, client, clock, store)
        self._outbox: OutboxReading | None = None

    @property
    def outbox(self) -> OutboxReading | None:
        """The executor outbox's free capacity as it last stated it, in a command answer or a
        reservation read (R2 section 7.2); ``None`` until it said."""
        return self._outbox

    @property
    def tools_available(self) -> bool:
        """Whether the executor said, in its last hello, that it serves dispatches (its
        worker profile holds or its test profile is set, and its cgroup is usable)."""
        tools = self.facts.document.get("tools") if self.facts else None
        return isinstance(tools, dict) and tools.get("available") is True

    def send(
        self, kind: ExecutorCommandKind, payload: dict[str, Any]
    ) -> tuple[ExecutorCommand, CommandReceipt | None]:
        """Record and send one command; the receipt is ``None`` when the answer was lost."""
        self.prepare()
        with self._store.transaction():
            command = self.record(kind, payload)
        return command, self.resend(command)

    def prepare(self) -> LinkFacts:
        """What :meth:`record` needs, asked for before any transaction is begun: a link that has
        not failed, and the executor's facts (a hello when none was answered yet)."""
        self._refuse_if_failed()
        return self.facts if self.facts is not None else self.hello()

    def record(self, kind: ExecutorCommandKind, payload: dict[str, Any]) -> ExecutorCommand:
        """Record one command, in the caller's transaction when there is one, with the link's
        next sequence number and the executor's epoch, before it is sent (intent before
        effect, section 8.6); send it with :meth:`resend` once the transaction has committed.
        The record keeps a reply's digest and size, never its body
        (:meth:`ExecutorCommand.recorded`). Raises :class:`LinkError` when no hello was
        answered (:meth:`prepare` first)."""
        self._refuse_if_failed()
        facts = self.facts
        if facts is None:
            raise LinkError("the executor has answered no hello yet")
        command_id = new_id()
        stamp = HostClockStamp.from_dict(self.clock_stamp())
        built: list[ExecutorCommand] = []

        def document_for(sequence: int) -> dict[str, Any]:
            command = ExecutorCommand(command_id, sequence, facts.epoch, kind, payload, stamp)
            built.append(command)
            return command.recorded()

        with self._store.transaction():
            self._store.insert_command(
                command_id, "executor", facts.epoch, kind.value, document_for, utc_now()
            )
        return built[0]

    def resend(self, command: ExecutorCommand, *, record: bool = True) -> CommandReceipt | None:
        """Send a recorded command (again: same id, same sequence); ``None`` when the answer
        was lost. *record* false leaves the receipt to the caller, which records it with what
        it implies in one transaction (a reply's forward). Raises :class:`LinkError` for an
        answer that is not a receipt for the command."""
        try:
            reply = self.exchange("POST", EXECUTOR_COMMANDS_PATH, command.to_dict())
        except LinkError:
            return None
        if reply.status != 200:
            return None
        return self._receipt(command.command_id, reply.document, record=record)

    def command_status(self, command_id: str, *, record: bool = True) -> CommandReceipt | None:
        """``GET /x1/commands/<id>``: the executor's receipt for a command, if it has one
        (``None``: never received); *record* as for :meth:`resend`. Raises :class:`LinkError`
        when it cannot be asked."""
        reply = self.exchange("GET", join_path(EXECUTOR_COMMANDS_PATH, command_id))
        if reply.status == 404:
            return None
        if reply.status != 200:
            raise LinkError(f"the executor did not answer for command {command_id}")
        return self._receipt(command_id, reply.document, record=record)

    def reply_receipt(self, reply_id: str) -> ExecutorReplyReceipt | None:
        """``GET /x1/replies/<reply_id>`` (R2 section 7.2): the executor's receipt for a reply,
        or ``None`` when it stores none. Raises :class:`LinkError` when it cannot be asked or
        its answer is not a receipt for that reply."""
        reply = self.exchange("GET", join_path(EXECUTOR_REPLIES_PATH, reply_id))
        if reply.status == 404:
            return None
        if reply.status != 200:
            raise LinkError(f"the executor did not answer for reply {reply_id} ({reply.status})")
        try:
            receipt = ExecutorReplyReceipt.from_dict(reply.document.get("receipt"))
        except ValueError as exc:
            raise LinkError(f"the executor's receipt for a reply is invalid: {exc}") from None
        if receipt.reply_id != reply_id:
            raise LinkError("the executor answered for another reply")
        return receipt

    def reservation(self, reservation_id: str) -> ExecutorReservation | None:
        """``GET /x1/reservations/<reservation_id>`` (R2 sections 6.6 and 7.2): the executor's
        record of a reservation, ``None`` when it stores none by that id. Raises
        :class:`LinkError` when it cannot be asked, when the executor cannot read its record
        (503) or serves no such route (404: an executor that predates reservations), or when
        its answer is not a record of that reservation."""
        reply = self.exchange("GET", join_path(EXECUTOR_RESERVATIONS_PATH, reservation_id))
        if reply.status != 200:
            raise LinkError(
                f"the executor did not answer for reservation {reservation_id} ({reply.status})"
            )
        if "reservation" not in reply.document:
            raise LinkError("the executor's answer for a reservation names none")
        self._note_outbox(reply.document)
        found = reply.document["reservation"]
        if found is None:
            return None
        try:
            row = ExecutorReservation.from_dict(found)
        except ValueError as exc:
            raise LinkError(f"the executor's record of a reservation is invalid: {exc}") from None
        if row.reservation.reservation_id != reservation_id:
            raise LinkError("the executor answered for another reservation")
        return row

    @staticmethod
    def reservation_answer(receipt: CommandReceipt, sent: CapacityReservation) -> ReservationAnswer:
        """The receipt of ``reserve_capacity`` or ``cancel_reservation`` read against the
        reservation it carried (:meth:`ReservationAnswer.from_receipt`). Raises
        :class:`LinkError` for a receipt that is not such an answer."""
        try:
            return ReservationAnswer.from_receipt(receipt, sent)
        except ValueError as exc:
            raise LinkError(
                f"the executor's answer for reservation {sent.reservation_id} is invalid: {exc}"
            ) from None

    def state(
        self,
        *,
        dispatch_id: str | None = None,
        after: int = 0,
        limit: int = 100,
        dispatches: int = 50,
    ) -> dict[str, Any]:
        """``GET /x1/state``: each dispatch's tool tree now and the executor's evidence."""
        query = {
            "dispatch": dispatch_id,
            "after": str(after) if after else None,
            "limit": str(limit),
            "dispatches": str(dispatches),
        }
        pairs = [(key, value) for key, value in query.items() if value is not None]
        reply = self.exchange("GET", f"{EXECUTOR_STATE_PATH}?{urlencode(pairs)}")
        if reply.status != 200 or not isinstance(reply.document.get("dispatches"), list):
            raise LinkError(f"the executor did not answer its state ({reply.status})")
        return reply.document

    def dispatch(self, dispatch_id: str) -> dict[str, Any] | None:
        """One dispatch's tool tree as the executor states it, or ``None`` if it has none."""
        found = self.state(dispatch_id=dispatch_id, limit=0)["dispatches"]
        return found[0] if found and isinstance(found[0], dict) else None

    def _receipt(
        self, command_id: str, document: dict[str, Any], *, record: bool = True
    ) -> CommandReceipt:
        try:
            receipt = CommandReceipt.from_dict(document.get("receipt"))
        except ValueError as exc:
            raise LinkError(f"the executor's receipt is invalid: {exc}") from None
        if receipt.command_id != command_id:
            raise LinkError("the executor answered for another command")
        self._note_outbox(document)
        if record:
            with self._store.transaction():
                self._store.record_receipt(command_id, receipt.to_dict(), utc_now())
        return receipt

    def _note_outbox(self, document: Mapping[str, Any]) -> None:
        """Keep the outbox's free capacity an answer states (``outbox_free``: bytes, or
        ``null`` when the executor could not read its record). An answer without it (a
        command's status read) leaves the last reading. An invalid value is logged and
        ignored: it only guides when the host asks."""
        if "outbox_free" not in document:
            return
        value = document["outbox_free"]
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value < 0
        ):
            LOG.warning("the executor stated an invalid outbox_free (%r); ignored", value)
            return
        facts = self.facts
        self._outbox = OutboxReading(value, None if facts is None else facts.epoch, utc_now())


def command_to_send(document: Mapping[str, Any], body: str | None = None) -> ExecutorCommand:
    """A recorded command as it is sent again (same id, same sequence): a ``deliver_reply``'s
    body put back from the reply's row, which must be the body its record names (its digest
    and size). Raises ``ValueError`` for a record that is not a command, or a reply's command
    without its body."""
    command = ExecutorCommand.from_dict(document)
    if command.kind is ExecutorCommandKind.DELIVER_REPLY:
        if body is None:
            raise ValueError("a reply's command is sent with the reply's body")
        payload = DeliverReply.from_recorded(command.payload, body).to_dict()
        command = replace(command, payload=payload)
    return command


class StreamIngest(Protocol):
    """Takes one answer of an executor stream (R2 section 6.2) and returns the stream's cursor."""

    def __call__(
        self, stream: EventClass, page: Mapping[str, Any], *, sent_ns: int, received_ns: int
    ) -> int: ...


class ExecutorStream:
    """One of the executor's event streams, read by a thread of its own (R2 section 6.2).

    Each read asks for the events after the host's cursor, the executor holding it up to
    ``MAX_WAIT_SECONDS`` until one arrives, and *ingest* takes the answer. The reader has a
    link client of its own, so its waits never hold up the executor link's exchanges or
    change their measurement (D29), and a failed read is tried again a second later. Every
    answer ingested, an empty one too (the stream's heartbeat), is a delivery: the host
    judges a missing final notice only while the state stream delivers (section 6.2, D18).
    """

    stream: EventClass
    thread_name = "orbital-host-stream"

    def __init__(
        self,
        client: LinkClient,
        ingest: StreamIngest,
        cursor: Callable[[EventClass], int],
        *,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._ingest = ingest
        self._cursor = cursor
        self._monotonic = monotonic
        self._stopped = threading.Event()
        # Held while an answer is ingested, so nothing is ingested once stop() has returned.
        self._gate = threading.Lock()
        self._delivered_at: float | None = None
        self._failing = False
        self._thread: threading.Thread | None = None

    def path(self, after: int) -> str:
        """The read of the events after *after*."""
        raise NotImplementedError

    def start(self) -> None:
        """Read on a thread of its own until :meth:`stop`."""
        thread = threading.Thread(target=self._run, name=self.thread_name, daemon=True)
        self._thread = thread
        thread.start()

    def stop(self) -> None:
        """Stop reading: once this returns, nothing more is ingested; a read in flight ends
        within its wait, its answer unused."""
        with self._gate:
            self._stopped.set()

    def join(self, timeout: float) -> None:
        """Wait up to *timeout* seconds for the thread to end."""
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)

    def delivered_within(self, seconds: float) -> bool:
        """Whether an answer was ingested in the last *seconds* seconds."""
        delivered = self._delivered_at
        return delivered is not None and self._monotonic() - delivered <= seconds

    def read_once(self) -> bool:
        """One read and its ingestion; ``False`` when either failed (logged once per outage)."""
        try:
            reply = self._client.call("GET", self.path(self._cursor(self.stream)))
        except LinkError as exc:
            return self._failed(str(exc))
        except Exception:  # the store closing under a stop, or a fault: logged, then retried
            if not self._stopped.is_set():
                LOG.exception("reading the executor's %s stream failed", self.stream.value)
            return False
        if reply.status != 200:
            return self._failed(f"the executor answered {reply.status}")
        with self._gate:
            if self._stopped.is_set():
                return True
            try:
                self._ingest(
                    self.stream,
                    reply.document,
                    sent_ns=reply.sent_ns,
                    received_ns=reply.received_ns,
                )
            except ValueError as exc:
                return self._failed(f"its answer was refused ({exc})")
            except Exception:  # a fault in the store: logged, then retried
                LOG.exception("ingesting the executor's %s stream failed", self.stream.value)
                return False
            self._delivered_at = self._monotonic()
        if self._failing:
            self._failing = False
            LOG.info("the executor's %s stream is read again", self.stream.value)
        return True

    def _run(self) -> None:
        while not self._stopped.is_set():
            if not self.read_once():
                self._stopped.wait(STREAM_RETRY_SECONDS)

    def _failed(self, reason: str) -> bool:
        if not self._failing:
            self._failing = True
            LOG.warning("the executor's %s stream cannot be read: %s", self.stream.value, reason)
        return False


class StateStream(ExecutorStream):
    """The executor's control events (R2 section 6.2), read from ``GET /x1/state`` with no
    dispatch and no record: everything a coordinator may act on arrives on this stream."""

    stream = EventClass.CONTROL
    thread_name = "orbital-host-events"

    def path(self, after: int) -> str:
        query = [
            ("events_after", str(after)),
            ("events_limit", str(MAX_PAGE_EVENTS)),
            ("wait", str(MAX_WAIT_SECONDS)),
            ("dispatches", "0"),
            ("limit", "0"),
        ]
        return f"{EXECUTOR_STATE_PATH}?{urlencode(query)}"
