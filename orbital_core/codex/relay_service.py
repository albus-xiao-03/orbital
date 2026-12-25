"""The relay service, ``orbital-codex serve`` (plan R1a 5.2, 5.7, 8.6; R3 7.1-7.3; D6, D8,
D18; probe mode: R3 12.5).

At start, in this order: its state directory (``0700``), its lock (a second relay on the same
state refuses to start, D8), non-dumpable (D18), its store bound to thread C, and a fresh
epoch. What the relay's earlier life left open ends first: its pending server requests and its
connections (``relay_restarted``), and its TUI's record. A TUI of that life still running (the
same process: this boot, its pid with its start time) is ended, so the relay runs one TUI. The
terminal commands that life left ``intended`` are settled ``application_unknown``, since how
much of their input reached its TUI is not known (R3 6.10).
Then Codex's app-server under a fresh capability token; the relay's own connection, resumed on
thread C; the TUI proxy (``tui.sock``) and the approval guard, which first settles the answers
a crash left ``intended`` (R3 6.10); the genuine TUI in the relay's PTY, through the proxy
(``codex --remote unix://<state>/tui.sock resume C``, D6), started only while the proxy's
socket is still the one the relay made; the attach socket; and the ``/r1/`` listener under the
relay key.

``serve --probe`` takes the same path on a scratch thread, in its own state directory,
whose store names the thread: on a store with no binding yet, the relay's connection starts a
thread (``thread/start``) and the store is bound to it for good. It also keeps the probe log
``<probe state>/probe-log.jsonl``, which F-C's operator sends (R3 12.5): a JSON line for
each notification and server request on every connection (the connection, its incarnation and
the message's sequence, the method, the thread, turn, item, request and approval ids, an item's
type and the status the message reports, and the SHA-256 of its parameters), and one for each
of the relay's events, never text; ``orbital-codex probe`` adds its own calls, holds and facts.
``/r1/status`` then names what the probe needs to find and check (``probe_setup``).

Server requests seen on either connection go to the board and never reach the TUI; the guard
answers each on the connection it arrived on. Thread C's notifications, as the relay's own
connection receives them, and the relay's events (the proxy's log of methods and verdicts,
the TUI's starts and ends, the connections) are kept in bounded feeds for ``/r1``'s
long-polls, in memory only; the log holds ids, methods and verdicts, never text. An
upkeep loop restarts the app-server if it exits, and then the TUI, and reconnects the relay's
connection if it drops; each connection is a new incarnation. :meth:`RelayService.handoff`
switches the writer (R3 7.3): ``probe`` stops the TUI, so only the structured path writes and
no one is its terminal's writer from then on, and ``tui`` starts it again with ``resume C``;
requests pending on the relay's own connection stay on the board. ``/r1/`` serves
the structured path (``relay_request_handler``): the status, the feeds' long-polls, the pending
set, answers through the guard, the allow-listed calls through ``thread_attachment`` (each turn
and interrupt once), outcome queries, the handoff, and in probe mode the raw answer. It serves
the TUI as a terminal too (R3 6.1, 6.6): each launch is one, with its facts, its output from an
offset and its screen; the host's input and resizes go in only through the TUI's arbiter
(``RelayTui``), each command one at a time, applied once per request id and recorded with its
outcome, a refusal too, so the outcome query answers it.
:meth:`RelayService.stop` stops ``/r1/`` taking requests, ends the TUI, closes the attach socket,
the proxy and the relay's connection, stops the app-server (each end recorded), then closes
the store and releases the lock.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import secrets
import signal
import stat
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, TypeVar

from orbital_core.bridges.auth.message_authenticator import MessageAuthenticator
from orbital_core.bridges.auth.nonce_cache import NonceCache
from orbital_core.bridges.models.attestation import Attestation
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.utils import format_time, is_uuid, parse_time, utc_now
from orbital_core.bridges.utils import (
    ExclusiveLock,
    boot_clock_ns,
    decode_base64,
    encode_base64,
    make_non_dumpable,
)
from orbital_core.codex.app_server_link import (
    RELAY_CONNECTION,
    TUI_CONNECTION,
    AppServerLink,
    AppServerLinkError,
    RequestId,
    ServerRequest,
    StaleConnectionError,
    canonical_digest,
    is_request_id,
)
from orbital_core.codex.app_server_process import (
    TUI_RELAY_RESTARTED,
    AppServerError,
    AppServerProcess,
    RelayTui,
    RestartPolicy,
    TuiLaunch,
    TuiScreen,
    TuiWrite,
    codex_version,
    tui_argv,
)
from orbital_core.codex.approval_guard import (
    APPLICATION_UNKNOWN,
    APPLIED,
    INTENDED,
    NOT_APPLIED,
    Answer,
    AnswerRefusedError,
    ApprovalGuard,
)
from orbital_core.codex.attestation_ledger import AttestationLedger, LedgerError
from orbital_core.codex.relay_config import RelayConfig
from orbital_core.codex.relay_request_handler import RelayRefusalError
from orbital_core.codex.relay_server import RelayServer
from orbital_core.codex.relay_store import (
    CommandRecord,
    LedgerEntry,
    OccurrenceRecord,
    RecordExistsError,
    RelayStore,
    RelayStoreError,
    TuiProcessRecord,
)
from orbital_core.codex.server_request_board import ServerRequestBoard
from orbital_core.codex.thread_attachment import ThreadAttachment
from orbital_core.codex.tui_proxy import AttachServer, ProxyError, ThreadLock, TuiProxy
from orbital_core.codex.utils import RELAY_SERVICE, RELEASE
from orbital_core.terminals.output_ring import DEFAULT_READ_LIMIT, RingRead
from orbital_core.terminals.pty_session import PtyProcess
from orbital_core.terminals.utils import boot_id, check_window_size, process_running

LOG = logging.getLogger(__name__)

RECONNECT_BACKOFF_SECONDS = (1.0, 2.0, 5.0, 10.0)
LINK_CLOSE_SECONDS = 5.0
SURVIVOR_GRACE_SECONDS = 5.0
"""How long an earlier life's TUI gets after ``SIGTERM``, and again after ``SIGKILL``."""
FINAL_REFUSALS = frozenset({-32700, -32600, -32601, -32602})
"""JSON-RPC 2.0's codes of an error in a request itself (parse error, invalid request, method
not found, invalid params): the same request is refused again. Codex 0.172.0 refuses so
(-32601) the turns of a thread its app-server started, until a new one resumes it."""
WRITER_TUI = "tui"
WRITER_PROBE = "probe"
WRITERS = frozenset({WRITER_TUI, WRITER_PROBE})
# The TUI as a terminal (R3 6.1, 6.6, 6.10): the host's two commands, the keys of each body
# (beside them, only the host's clock stamp, which the relay does not read), how long after the
# host recorded a command it may still apply (host and relay share one machine in R3, so the
# relay's clock stands for the host's), and the most bytes one output read returns (256 KiB)
TERMINAL_INPUT_ACTION = "terminal_input"
TERMINAL_RESIZE_ACTION = "terminal_resize"
TERMINAL_ACTIONS = frozenset({TERMINAL_INPUT_ACTION, TERMINAL_RESIZE_ACTION})
INPUT_KEYS = frozenset({"request_id", "data", "recorded_at", "pending_version"})
RESIZE_KEYS = frozenset({"request_id", "rows", "cols", "recorded_at", "pending_version"})
WINDOW_SECONDS = 10.0
WINDOW_PASSED = "window_passed"
TERMINAL_READ_LIMIT = DEFAULT_READ_LIMIT
NOTIFICATION_FEED_ENTRIES = 4096
NOTIFICATION_FEED_BYTES = 16 * 1024 * 1024
EVENT_FEED_ENTRIES = 2048
EVENT_FEED_BYTES = 1024 * 1024
FEED_PAGE_LIMIT = 500
PROBE_LOG_NAME = "probe-log.jsonl"
PROBE_LOG_MAX_BYTES = 64 * 1024 * 1024
# What a probe-log record may carry as an id (text, or an integer of as many digits), and
# as a word: an item's type, a status, each part of a method (no text)
MAX_LOGGED_ID = 256
_LOGGED_INTEGER_BOUND = 10**MAX_LOGGED_ID
_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")

_T = TypeVar("_T")


class RelayStartError(Exception):
    """The relay cannot start (its state, the app-server or thread C)."""


@dataclass(frozen=True, slots=True)
class _TerminalCommand:
    """A terminal command as the host recorded it (R3 6.6, 6.10): its request id, its action
    and its digest, which a copy repeats (the terminal's id with the bytes' SHA-256 and length,
    or with the size; never the time or the pending version, so a retry is a copy), and what
    its admission reads."""

    request_id: str
    action: str
    digest: str
    recorded_at: datetime
    pending_version: int | None


class Feed:
    """A bounded feed for ``/r1``'s long-polls (R3 7.1, 9.1), in memory only: entries numbered
    from 1 in arrival order, the newest kept within *max_entries* and *max_bytes* (each entry
    measured as JSON). A reader names the last number it has; it is told ``gap`` when entries
    after it were dropped, or when it names one this feed never had (another life's)."""

    def __init__(self, *, max_entries: int, max_bytes: int) -> None:
        if max_entries < 1 or max_bytes < 1:
            raise ValueError("a feed keeps at least one entry")
        self._max_entries = max_entries
        self._max_bytes = max_bytes
        self._entries: deque[tuple[int, int, dict[str, Any]]] = deque()
        self._bytes = 0
        self._last = 0
        self._changed = threading.Condition()

    @property
    def last(self) -> int:
        """The newest entry's number (0 before the first)."""
        with self._changed:
            return self._last

    def append(self, entry: Mapping[str, Any]) -> int:
        """Add *entry* (JSON-serializable); its number. The newest entry is always kept."""
        size = len(json.dumps(entry, ensure_ascii=False, default=str))
        with self._changed:
            self._last += 1
            number = self._last
            self._entries.append((number, size, {"seq": number, **entry}))
            self._bytes += size
            while len(self._entries) > 1 and (
                len(self._entries) > self._max_entries or self._bytes > self._max_bytes
            ):
                _, dropped, _ = self._entries.popleft()
                self._bytes -= dropped
            self._changed.notify_all()
        return number

    def page(
        self, after: int, *, limit: int = FEED_PAGE_LIMIT, wait_seconds: float = 0.0
    ) -> dict[str, Any]:
        """The entries after number *after*, at most *limit*, waiting up to *wait_seconds* for
        one when there is none yet: ``{"entries", "last", "earliest", "gap"}``."""
        if after < 0 or limit < 1:
            raise ValueError("a page starts after an entry number, with a positive limit")
        with self._changed:
            if after <= self._last:
                self._changed.wait_for(lambda: self._last > after, max(0.0, wait_seconds))
            earliest = self._entries[0][0] if self._entries else self._last + 1
            entries = [entry for number, _, entry in self._entries if number > after][:limit]
            return {
                "entries": entries,
                "last": self._last,
                "earliest": earliest,
                "gap": after > self._last or after + 1 < earliest,
            }


def probe_log_path(state_dir: Path) -> Path:
    """Probe mode's log, in the probe state directory (R3 12.5)."""
    return state_dir / PROBE_LOG_NAME


# The fields each probe-log line has of its own, which no record's fields may name
LINE_FIELDS = frozenset({"record", "writer", "at"})


class ProbeLog:
    """Probe mode's log (R3 12.5): JSON lines, each appended by one write, so the relay and
    ``orbital-codex probe`` both add to it; ids, methods, digests and statuses, never text. A
    method or an id is kept only in its bounded form, whoever gave it (:func:`logged_fields`).

    It is opened without following a link, and only as a regular file of this user, mode
    ``0600``. Each line's ``record``, ``writer`` and ``at`` are the log's own: a record whose
    fields name one of them is dropped, so that none passes for another writer's, another
    time's or another kind. A record that cannot be written is dropped with one warning and
    never stops its writer; once the file would pass *max_bytes*, a ``log_full`` record ends
    it.
    """

    def __init__(
        self,
        path: Path,
        writer: str,
        *,
        max_bytes: int = PROBE_LOG_MAX_BYTES,
        log: logging.Logger | None = None,
    ) -> None:
        self.path = path
        self.writer = writer
        self._max_bytes = max_bytes
        self._log = log or LOG
        self._guard = threading.Lock()
        self._fd: int | None = None
        self._warned = False
        self._full = False

    def open(self) -> None:
        """Open the log, creating it; raises ``OSError`` for a link, or for anything but a
        regular file of this user. A FIFO at the path is refused too, without waiting for a
        reader (``O_NONBLOCK``, which does not change a regular file's writes)."""
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC
        fd = os.open(self.path, flags | os.O_NONBLOCK, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
                raise OSError(f"{self.path} is not a regular file of this user")
            if stat.S_IMODE(info.st_mode) != 0o600:
                os.fchmod(fd, 0o600)
        except BaseException:
            os.close(fd)
            raise
        with self._guard:
            previous, self._fd = self._fd, fd
        if previous is not None:
            os.close(previous)

    def close(self, last: str | None = None, fields: Mapping[str, Any] | None = None) -> None:
        """Close the log. With *last*, append that record first, under the same hold: a record
        another thread writes after it is dropped, never put after it (``relay_stopped`` ends
        the relay's lines)."""
        line = None if last is None else self._line(last, fields or {})
        with self._guard:
            if last is not None and line is not None:
                self._append(last, *line)
            fd, self._fd = self._fd, None
        if fd is not None:
            os.close(fd)

    def write(self, record: str, fields: Mapping[str, Any], *, at: str | None = None) -> None:
        """Append one record: its kind *record*, the writer and the time (*at*, by default
        now), then *fields*."""
        line = self._line(record, fields, at)
        if line is not None:
            with self._guard:
                self._append(record, *line)

    def _line(
        self, record: str, fields: Mapping[str, Any], at: str | None = None
    ) -> tuple[bytes, str] | None:
        """The record's line and its time; ``None``, with the warning, if its fields name the
        line's own (:data:`LINE_FIELDS`) or it is not JSON."""
        clash = sorted(LINE_FIELDS.intersection(fields))
        if clash:
            self._warn(f"a {record} record names the line's own {', '.join(clash)}")
            return None
        at = at or format_time(utc_now())
        try:
            entry = {"record": record, "writer": self.writer, "at": at, **logged_fields(fields)}
            return _log_line(entry), at
        except (TypeError, ValueError) as exc:
            self._warn(f"a {record} record is not JSON ({exc})")
            return None

    def _append(self, record: str, data: bytes, at: str) -> None:
        """Write one line, or ``log_full`` in its place once the file would pass the bound;
        the caller holds the guard."""
        fd = self._fd
        if fd is None or self._full:
            return
        try:
            if os.fstat(fd).st_size + len(data) > self._max_bytes:
                self._full = True
                data = _log_line(
                    {
                        "record": "log_full",
                        "writer": self.writer,
                        "at": at,
                        "max_bytes": self._max_bytes,
                    }
                )
            written = os.write(fd, data)
        except OSError as exc:
            self._warn(f"a {record} record was not written ({exc})")
            return
        if written != len(data):
            self._warn(f"a {record} record was cut short ({written} of {len(data)} bytes)")

    def _warn(self, why: str) -> None:
        if not self._warned:
            self._warned = True
            self._log.warning("probe log %s: %s; later failures are not reported", self.path, why)


def _log_line(entry: Mapping[str, Any]) -> bytes:
    """One JSON line, ASCII only (``ensure_ascii``), keys sorted; strict JSON (no ``NaN``)."""
    text = json.dumps(entry, sort_keys=True, separators=(",", ":"), default=str, allow_nan=False)
    return (text + "\n").encode()


def message_fields(params: Mapping[str, Any]) -> dict[str, Any]:
    """What a notification's parameters may give the probe log: its thread, turn, item,
    approval and server-request ids, an item's type and client id, and the status it reports
    (the item's, else the turn's, else its own, else the thread's), never its text."""
    thread = _mapping(params.get("thread"))
    turn = _mapping(params.get("turn"))
    item = _mapping(params.get("item"))
    request_id = params.get("requestId")
    status = next(
        (
            found
            for found in (
                logged_word(item.get("status")),
                logged_word(turn.get("status")),
                logged_word(params.get("status")),
                logged_word(thread.get("status")),
            )
            if found is not None
        ),
        None,
    )
    fields = {
        "thread_id": logged_id(params.get("threadId")) or logged_id(thread.get("id")),
        "turn_id": logged_id(params.get("turnId")) or logged_id(turn.get("id")),
        "item_id": logged_id(params.get("itemId")) or logged_id(item.get("id")),
        "item_type": logged_word(item.get("type")),
        "client_id": logged_id(item.get("clientId")),
        "approval_id": logged_id(params.get("approvalId")),
        "rpc_request_id": logged_request_id(request_id),
        "status": status,
    }
    return {name: value for name, value in fields.items() if value is not None}


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, dict) else {}


def logged_id(value: object) -> str | None:
    """An id as the probe log keeps it: text of 1 to ``MAX_LOGGED_ID`` characters."""
    return value if isinstance(value, str) and 0 < len(value) <= MAX_LOGGED_ID else None


def logged_word(value: object) -> str | None:
    """A type or status word (a status object's ``type``), never free text."""
    if isinstance(value, dict):
        value = value.get("type")
    return value if isinstance(value, str) and _TOKEN.fullmatch(value) else None


def logged_method(value: object) -> str | None:
    """A JSON-RPC method as the probe log keeps it: words joined by ``/`` (such as
    ``item/commandExecution/requestApproval``), of at most ``MAX_LOGGED_ID`` characters."""
    if not isinstance(value, str) or len(value) > MAX_LOGGED_ID:
        return None
    return value if all(_TOKEN.fullmatch(part) for part in value.split("/")) else None


def logged_request_id(value: object) -> RequestId | None:
    """A JSON-RPC request id as the probe log keeps it: an integer of at most
    ``MAX_LOGGED_ID`` digits, or text as :func:`logged_id` keeps it."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value if abs(value) < _LOGGED_INTEGER_BOUND else None
    return logged_id(value)


# The fields that may hold what a peer sent, each kept only in its bounded form
_LOGGED_FORMS: dict[str, Callable[[object], object]] = {
    "method": logged_method,
    "id": logged_request_id,
    "request_id": logged_request_id,
    "rpc_request_id": logged_request_id,
    "thread_id": logged_id,
    "codex_thread_id": logged_id,
    "turn_id": logged_id,
    "item_id": logged_id,
    "approval_id": logged_id,
    "client_id": logged_id,
}


def logged_fields(fields: Mapping[str, Any]) -> dict[str, Any]:
    """*fields* as a probe-log line or a relay event keeps them: a method, a request id, and a
    thread, turn, item, approval or client id only in its bounded form (``None`` if it has
    none), whoever gave it; every other field as it is."""
    return {
        name: _LOGGED_FORMS[name](value) if name in _LOGGED_FORMS else value
        for name, value in fields.items()
    }


class RelayService:
    """One relay for one Codex sandbox and one thread."""

    def __init__(
        self,
        config: RelayConfig,
        *,
        log: logging.Logger | None = None,
        environment: Mapping[str, str] | None = None,
    ) -> None:
        self.config = config
        self.log = log or LOG
        self._environment = environment
        self._lock = ExclusiveLock(config.lock_path, "relay")
        self._app_server = AppServerProcess(config.codex_bin, environment=environment)
        self._store: RelayStore | None = None
        self._board: ServerRequestBoard | None = None
        self._ledger: AttestationLedger | None = None
        self._link: AppServerLink | None = None
        self._thread_lock: ThreadLock | None = None
        self._proxy: TuiProxy | None = None
        self._guard: ApprovalGuard | None = None
        self._attachment: ThreadAttachment | None = None
        self._tui: RelayTui | None = None
        self._attach: AttachServer | None = None
        self._server: RelayServer | None = None
        self._threads: list[threading.Thread] = []
        self._stopping = threading.Event()
        self._handoff = threading.Lock()
        self._records = threading.Lock()
        self._terminal_commands = threading.Lock()
        """Makes the host's terminal commands one at a time, so a copy waits for its first."""
        self._tui_records: dict[tuple[int, int | None], str] = {}
        self._boot_id = ""
        self._writer = WRITER_TUI
        self._reconcile_due = True
        self._crash_left: tuple[str, ...] = ()
        """The request ids of the commands an earlier life left ``intended``, read at the
        start before ``/r1/`` serves: the only ones a recovery settles."""
        self._tui_restart_due = False
        self.notifications = Feed(
            max_entries=NOTIFICATION_FEED_ENTRIES, max_bytes=NOTIFICATION_FEED_BYTES
        )
        """Thread C's notifications on the relay's own connection."""
        self.events = Feed(max_entries=EVENT_FEED_ENTRIES, max_bytes=EVENT_FEED_BYTES)
        """The relay's events: ids, methods, verdicts and process facts, never text."""
        self.epoch = secrets.token_hex(16)
        self.started_at: datetime | None = None
        self.codex_thread_id: str | None = config.codex_thread_id
        """Thread C; in probe mode, the scratch thread once the store names it."""
        self._codex_version: str | None = None
        self._lease: dict[str, Any] | None = None
        self._reconnects = 0
        self._next_attempt = 0.0
        self._probe_log: ProbeLog | None = None

    # --- parts ------------------------------------------------------------------------------

    @property
    def port(self) -> int:
        if self._server is None:
            raise RuntimeError("the relay is not serving")
        return self._server.port

    @property
    def store(self) -> RelayStore:
        return _started(self._store)

    @property
    def board(self) -> ServerRequestBoard:
        return _started(self._board)

    @property
    def guard(self) -> ApprovalGuard:
        return _started(self._guard)

    @property
    def attachment(self) -> ThreadAttachment:
        """The structured path's reads and writes on thread C (``/r1/rpc``)."""
        return _started(self._attachment)

    @property
    def ledger(self) -> AttestationLedger:
        return _started(self._ledger)

    @property
    def link(self) -> AppServerLink:
        """The relay's own connection to the app-server."""
        return _started(self._link)

    @property
    def thread_lock(self) -> ThreadLock:
        return _started(self._thread_lock)

    @property
    def proxy(self) -> TuiProxy:
        return _started(self._proxy)

    @property
    def tui(self) -> RelayTui:
        return _started(self._tui)

    @property
    def attach(self) -> AttachServer:
        return _started(self._attach)

    @property
    def app_server_pid(self) -> int | None:
        return self._app_server.pid

    @property
    def app_server_running(self) -> bool:
        return self._app_server.running

    @property
    def writer(self) -> str:
        """``tui`` (the TUI runs beside the structured path) or ``probe`` (handed off)."""
        return self._writer

    # --- life cycle -------------------------------------------------------------------------

    def start(self) -> None:
        """Start everything in order; raises on the first failure, leaving nothing running."""
        try:
            self._start()
        except BaseException:
            self._close()
            raise

    def _start(self) -> None:
        config = self.config
        state = config.state_dir
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        if state.stat().st_uid != os.geteuid():
            raise RelayStartError(f"{state} belongs to another user")
        state.chmod(0o700)
        self._lock.acquire()
        if not make_non_dumpable():
            self.log.warning("the relay could not make itself non-dumpable (D18)")
        if config.probe:
            probe_log = ProbeLog(probe_log_path(state), "relay", log=self.log)
            try:
                probe_log.open()
            except OSError as exc:
                raise RelayStartError(f"the probe log cannot be opened ({exc})") from None
            self._probe_log = probe_log
        self._boot_id = boot_id()
        store = RelayStore.open(
            config.store_path, release=RELEASE, codex_thread_id=config.codex_thread_id
        )
        self._store = store
        self.codex_thread_id = store.codex_thread_id
        board = ServerRequestBoard(store, on_alert=self._on_alert)
        self._board = board
        ended = board.end_previous_lives()
        if ended:
            self.log.info("%d server requests of the relay's earlier life ended", ended)
        self._end_previous_tuis(store)
        # Read before /r1/ serves, when every command still intended is an earlier life's
        self._crash_left = self._left_commands(store)
        self.started_at = utc_now()
        self._codex_version = codex_version(config.codex_bin, self._environment)
        try:
            self._app_server.start(config.app_server_start_seconds)
        except AppServerError as exc:
            raise RelayStartError(str(exc)) from None
        self._event({"event": "app_server_started", "pid": self._app_server.pid})
        if self.codex_thread_id is not None:
            self._take_thread(self.codex_thread_id)
        link = AppServerLink(
            self.codex_thread_id,
            self._on_notification,
            on_server_request=self._on_server_request,
            on_closed=self._on_link_closed,
        )
        self._link = link
        try:
            self._connect()
        except (AppServerLinkError, AppServerError) as exc:
            if self.codex_thread_id is None:
                raise RelayStartError(f"no scratch thread can be started ({exc})") from None
            raise RelayStartError(
                f"thread {self.codex_thread_id} cannot be resumed ({exc})"
            ) from None
        if self.codex_thread_id is None:
            self._bind_scratch_thread(store, link)
        thread = _started(self.codex_thread_id)
        proxy = TuiProxy(
            config.tui_socket_path, self.thread_lock, self._upstream, _ProxyEvents(self)
        )
        self._proxy = proxy
        proxy.start()
        self._guard = ApprovalGuard(store, board, {RELAY_CONNECTION: link, TUI_CONNECTION: proxy})
        self._attachment = ThreadAttachment(store, link, self.thread_lock, board, thread)
        self._reconcile()
        tui = RelayTui(
            tui_argv(config.codex_bin, config.tui_socket_path, thread),
            _TuiEvents(self),
            environment=self._environment,
            rows=config.tui_rows,
            columns=config.tui_columns,
            capacity=config.terminal_ring_bytes,
            policy=RestartPolicy(
                config.tui_restart_initial_seconds,
                config.tui_restart_max_seconds,
                config.tui_restart_reset_seconds,
            ),
            ready=self._tui_ready,
            answers=self._tui_answers,
        )
        self._tui = tui
        attach = AttachServer(
            config.attach_socket_path,
            tui,
            code_seconds=config.attach_token_seconds,
            on_event=self._event,
            command="orbital-codex attach --probe" if config.probe else "orbital-codex attach",
        )
        self._attach = attach
        attach.start()
        tui.start()
        self._server = RelayServer(
            (config.bind, config.port),
            self,
            log=self.log,
            max_request_bytes=config.max_request_bytes,
            socket_timeout_seconds=config.socket_timeout_seconds,
            authenticator=MessageAuthenticator(
                config.key,
                clock_skew_seconds=config.clock_skew_seconds,
                nonce_cache=NonceCache(ttl_seconds=2 * config.clock_skew_seconds),
            ),
        )
        serve = threading.Thread(target=self._server.serve_forever, name="relay-r1", daemon=True)
        upkeep = threading.Thread(target=self._upkeep_loop, name="relay-upkeep", daemon=True)
        self._threads = [serve, upkeep]
        for running in self._threads:
            running.start()
        self._probe_write(
            "relay_started",
            {
                "epoch": self.epoch,
                "pid": os.getpid(),
                "codex_thread_id": thread,
                "bind": config.bind,
                "port": self._server.port,
                "release": RELEASE,
                "codex_version": self._codex_version,
            },
        )
        self.log.info(
            "relay serving /r1/ on %s:%s for thread %s (epoch %s)%s",
            config.bind,
            self._server.port,
            thread,
            self.epoch,
            ", probe mode" if config.probe else "",
        )

    def serve_forever(self) -> None:
        """Block until :meth:`stop`."""
        self._stopping.wait()

    def stop(self) -> None:
        """Stop (idempotent): ``/r1/`` takes no more requests; then the TUI ends (``stopped``),
        the attach socket, the proxy and the relay's connection close and the app-server stops,
        each end recorded; then the store closes and the lock is released."""
        self._stopping.set()
        if self._server is not None:
            self._server.shutdown()
        for thread in self._threads:
            if thread is not threading.current_thread():
                thread.join(timeout=10)
        self._threads = []
        self._close()

    def _close(self) -> None:
        self._stopping.set()
        with self._handoff:
            tui = self._tui
            if tui is not None:
                tui.stop()
        if self._attach is not None:
            self._attach.close()
        if self._proxy is not None:
            self._proxy.close()
        if self._server is not None:
            self._server.server_close()
            self._server = None
        if self._link is not None:
            self._link.close(wait_seconds=LINK_CLOSE_SECONDS)
        self._app_server.stop()
        store, self._store = self._store, None
        if store is not None:
            store.close()
        probe_log, self._probe_log = self._probe_log, None
        if probe_log is not None:  # the relay's last line, whatever a late thread still writes
            probe_log.close("relay_stopped", {"epoch": self.epoch})
        self._lock.release()

    # --- thread C ---------------------------------------------------------------------------

    def _take_thread(self, thread: str) -> None:
        self.codex_thread_id = thread
        self._ledger = AttestationLedger(self.store, thread)
        self._thread_lock = ThreadLock(thread)

    def _bind_scratch_thread(self, store: RelayStore, link: AppServerLink) -> None:
        """Probe mode's first start (R3 12.5): bind the store, for good, to the thread the
        relay's connection just started."""
        thread = link.codex_thread_id
        if thread is None:  # pragma: no cover - open() sets it or raises
            raise RelayStartError("the app-server's answer names no thread")
        store.bind_thread(thread)
        self._take_thread(thread)
        self.log.info("probe mode: scratch thread %s started, the store bound to it", thread)
        self._event({"event": "scratch_thread_bound", "codex_thread_id": thread})

    def _left_commands(self, store: RelayStore) -> tuple[str, ...]:
        """The commands the relay's earlier life left ``intended``, read before ``/r1/``
        serves: the request ids of its answers and writes, which the reconcilers settle (R3
        6.10). Its terminal commands are settled here, ``application_unknown`` with no result,
        since how many of their bytes reached that life's TUI is not known; on a store failure
        they stay ``intended`` until a later start."""
        left = store.commands(state=INTENDED, limit=None)
        terminal = [command.request_id for command in left if command.action in TERMINAL_ACTIONS]
        if terminal:
            now = utc_now()
            try:
                with store.transaction():
                    for request_id in terminal:
                        store.settle_command(request_id, APPLICATION_UNKNOWN, now)
            except RelayStoreError:
                self.log.exception(
                    "%d terminal commands left intended stay so: settling them failed",
                    len(terminal),
                )
            else:
                self.log.info(
                    "%d terminal commands left intended settled as application unknown",
                    len(terminal),
                )
        return tuple(
            command.request_id for command in left if command.action not in TERMINAL_ACTIONS
        )

    def _reconcile(self) -> None:
        """Settle the answers and the turns and interrupts a crash left ``intended`` (R3 6.10),
        against ``thread/read`` with its turns; if that read fails, later (the outcomes are
        final, and nothing is sent again). A refusal of the read itself (``FINAL_REFUSALS``)
        comes again, so no read will report them: they are settled at once from no thread
        document, "delivery unknown" unless the ledger shows an answer sent. (Codex 0.172.0
        refuses so the turns of a thread its app-server started; a recovery's app-server is a
        new one, which resumes the thread and reads them.) Only the commands found
        ``intended`` at the start are settled: a later try runs while ``/r1/`` serves, and a
        command of this life is ``intended`` while it is sent."""
        left = self._crash_left
        if not left:
            self._reconcile_due = False
            return
        try:
            answer = self.link.request(
                "thread/read", {"threadId": self.codex_thread_id, "includeTurns": True}
            )
        except AppServerLinkError as exc:
            if exc.code not in FINAL_REFUSALS:
                self.log.warning("commands left intended wait: thread/read failed (%s)", exc)
                return
            self.log.warning(
                "thread/read cannot report what a crash left intended (%s): settled as "
                "delivery unknown, an answer the ledger shows sent as applied",
                exc,
            )
            answer = {}
        found = answer.get("thread")
        thread = found if isinstance(found, dict) else None
        answers = self.guard.reconcile(thread, left)
        writes = self.attachment.reconcile(thread, left)
        self._crash_left = ()
        self._reconcile_due = False
        self.log.info(
            "%d answers and %d writes left intended by a crash settled", len(answers), len(writes)
        )

    # --- the app-server ---------------------------------------------------------------------

    def _connect(self) -> None:
        """Open the relay's connection as a new incarnation, recorded before any message can
        name it."""
        board, link = self.board, self.link
        incarnation = str(uuid.uuid4())
        board.begin_connection(incarnation, RELAY_CONNECTION, self.epoch, self._app_server.pid)
        try:
            link.open(self._app_server.url, self._app_server.token, incarnation=incarnation)
        except (AppServerLinkError, AppServerError):
            board.end_connection(incarnation)  # also when its reader reported it: idempotent
            raise
        self._event(
            {
                "event": "connected",
                "connection": RELAY_CONNECTION,
                "incarnation": incarnation,
                # The policy in force, as the app-server answered thread/resume (thread/start
                # at probe mode's first start)
                "policy": link.policy,
            }
        )

    def _on_link_closed(self, incarnation: str) -> None:
        board = self._board
        if board is not None:
            board.end_connection(incarnation)
        self._event(
            {"event": "disconnected", "connection": RELAY_CONNECTION, "incarnation": incarnation}
        )
        if not self._stopping.is_set():
            self.log.warning("the relay's app-server connection %s closed", incarnation)

    def _on_notification(
        self, incarnation: str, sequence: int, method: str, params: Mapping[str, Any]
    ) -> None:
        lock = self._thread_lock
        if lock is not None:
            lock.learn({"params": params})
        ledger = self._ledger
        if ledger is not None:
            try:
                ledger.observe(incarnation, method, params)
            except Exception:  # the board and the feed still take it
                self.log.exception("the attestation ledger failed on %s", method)
        board = self._board
        if board is not None:
            try:
                board.on_notification(incarnation, sequence, method, params)
            except Exception:  # the feed still takes it
                self.log.exception("the server-request board failed on %s", method)
        self.notifications.append(
            {
                "at": format_time(utc_now()),
                "incarnation": incarnation,
                "sequence": sequence,
                "method": method,
                "params": params,
            }
        )
        self._probe_notification(RELAY_CONNECTION, incarnation, sequence, method, params)

    def _on_server_request(self, request: ServerRequest) -> None:
        self._probe_request(request)
        self.board.add(request)
        self._event(
            {
                "event": "server_request",
                "connection": request.connection,
                "incarnation": request.incarnation,
                "sequence": request.sequence,
                "method": request.method,
                "request_id": request.request_id,
                "declined": request.declined,
            }
        )

    def _on_alert(self, record: OccurrenceRecord) -> None:
        self.log.warning(
            "server request %s (%s) was answered by a client the relay does not know",
            record.occurrence_id,
            record.method,
        )
        self._event(
            {
                "event": "answered_by_unknown_client",
                "occurrence_id": record.occurrence_id,
                "method": record.method,
            }
        )

    def _upstream(self) -> tuple[str, str]:
        if not self._app_server.running:
            raise ProxyError("the app-server is not running")
        return self._app_server.url, self._app_server.token

    def _upkeep_loop(self) -> None:
        while not self._stopping.wait(self.config.upkeep_interval_seconds):
            try:
                self.upkeep()
            except Exception:
                self.log.exception("relay upkeep failed")

    def upkeep(self) -> None:
        """Expire attestations; restart the app-server (and then the TUI) or reconnect the
        relay's connection when needed; settle what a crash left ``intended``."""
        ledger = self._ledger
        if ledger is not None:
            ledger.entries(limit=1)
        link = self._link
        if link is None or self._stopping.is_set():
            return
        if link.connected and self._app_server.running:
            self._reconnects = 0
            self._after_connect()
            return
        now = time.monotonic()
        if now < self._next_attempt:
            return
        delay = RECONNECT_BACKOFF_SECONDS[min(self._reconnects, len(RECONNECT_BACKOFF_SECONDS) - 1)]
        self._reconnects += 1
        self._next_attempt = now + delay
        try:
            if not self._app_server.running:
                self.log.warning("the app-server is not running; starting it again")
                link.close()
                if self._proxy is not None:
                    self._proxy.close_sessions()
                self._app_server.start(self.config.app_server_start_seconds)
                self._tui_restart_due = True
                self._event({"event": "app_server_started", "pid": self._app_server.pid})
            self._connect()
        except (AppServerError, AppServerLinkError) as exc:
            self.log.warning("the relay cannot reach thread %s yet: %s", self.codex_thread_id, exc)
            return
        self.log.info("the relay's connection to thread %s is back", self.codex_thread_id)
        self._after_connect()

    def _after_connect(self) -> None:
        if self._reconcile_due:
            self._reconcile()
        tui = self._tui
        if self._tui_restart_due and tui is not None:
            self._tui_restart_due = False
            tui.restart()  # on the new app-server, through the proxy's new upstream

    # --- the TUI ----------------------------------------------------------------------------

    def _tui_ready(self) -> bool:
        """Whether the relay vouches for the TUI's socket: still the one the proxy made."""
        proxy = self._proxy
        if proxy is not None and proxy.path_intact():
            return True
        self.log.error(
            "the TUI's socket %s is not the relay's: no TUI starts", self.config.tui_socket_path
        )
        self._event({"event": "tui_socket_replaced"})
        return False

    def _tui_answers(self) -> bool:
        """Whether the TUI's screen model answers its queries (the cursor's position, the
        terminal's attributes): not while a terminal is attached, which answers them itself
        (R3 6.6). Asked under the output ring's lock; takes the attach server's guard."""
        attach = self._attach
        return attach is None or not attach.attached

    def _tui_started(self, facts: PtyProcess) -> None:
        """A start of the TUI: the proxy admits its process, and the store records it under
        its launch's id, the terminal's (R3 6.1), with the launch's publication time."""
        proxy = self._proxy
        if proxy is not None:
            proxy.admit(facts.pid, facts.start_time)
        tui = self._tui
        launch = None if tui is None else tui.launch_of(facts)
        started_at = None if launch is None else launch.started_at
        if launch is None or started_at is None:  # a launch is published before it is reported
            self.log.warning("the TUI (pid %s) is no launch the relay knows", facts.pid)
            record_id, started_at = str(uuid.uuid4()), utc_now()
        else:
            record_id = launch.terminal_id
        with self._records:
            self._tui_records[(facts.pid, facts.start_time)] = record_id
        store = self._store
        if store is not None:
            record = TuiProcessRecord(
                tui_process_id=record_id,
                relay_epoch=self.epoch,
                pid=facts.pid,
                start_time=facts.start_time or 0,  # 0: it ended before its start time was read
                boot_id=self._boot_id,
                started_at=started_at,
                ended_at=None,
                exit_status=None,
                end_reason=None,
            )
            try:
                store.record_tui_start(record)
            except RelayStoreError:
                self.log.exception("the start of the TUI (pid %s) was not recorded", facts.pid)
        self._event({"event": "tui_started", "pid": facts.pid, "tui_process_id": record_id})

    def _tui_ended(self, facts: PtyProcess, status: int | None, reason: str) -> None:
        proxy = self._proxy
        if proxy is not None:
            proxy.revoke()
        with self._records:
            record_id = self._tui_records.pop((facts.pid, facts.start_time), None)
        store = self._store
        if store is not None and record_id is not None:
            try:
                store.record_tui_end(record_id, utc_now(), status, reason)
            except RelayStoreError:
                self.log.exception("the end of the TUI (pid %s) was not recorded", facts.pid)
        self._event(
            {
                "event": "tui_ended",
                "pid": facts.pid,
                "tui_process_id": record_id,
                "status": status,
                "reason": reason,
            }
        )

    def _end_previous_tuis(self, store: RelayStore) -> None:
        """End the TUI records the relay's earlier life left open, and that TUI itself if it
        still runs (this boot, its pid with its start time)."""
        records = store.tui_processes(unended=True, limit=1_000_000)
        for record in records:
            if (
                record.boot_id == self._boot_id
                and record.start_time > 0
                and process_running(record.pid, record.start_time)
            ):
                self.log.warning(
                    "the TUI of the relay's earlier life runs (pid %s): ending it", record.pid
                )
                _end_process(record.pid, record.start_time)
        now = utc_now()
        with store.transaction():
            for record in records:
                store.record_tui_end(record.tui_process_id, now, None, TUI_RELAY_RESTARTED)
        for record in records:
            self._event(
                {
                    "event": "tui_ended",
                    "pid": record.pid,
                    "tui_process_id": record.tui_process_id,
                    "status": None,
                    "reason": TUI_RELAY_RESTARTED,
                }
            )

    def handoff(self, writer: str) -> dict[str, Any]:
        """Switch the writer: ``probe`` stops the TUI, so only the structured path writes, and
        no one is its terminal's writer from then on; ``tui`` starts it again with ``resume C``
        as a new terminal (R3 7.3). The switch is an event. Requests
        pending on the relay's own connection stay on the board; one seen on the TUI's alone
        ends ``connection_ended`` as the TUI stops, so after a switch to ``probe`` the
        structured path answers an approval only if the app-server sent it on the relay's
        connection too. Raises :class:`RelayRefusalError`."""
        if writer not in WRITERS:
            raise RelayRefusalError(400, ErrorCode.INVALID_REQUEST, "The writer is tui or probe.")
        with self._handoff:
            if self._stopping.is_set():
                raise RelayRefusalError(503, ErrorCode.SERVER_BUSY, "The relay is stopping.")
            tui = self.tui
            previous, self._writer = self._writer, writer
            if writer == WRITER_PROBE:
                tui.stop(release_at=utc_now())
            else:
                tui.start()
        self.log.info("writer handoff: %s to %s", previous, writer)
        self._event({"event": "handoff", "from": previous, "to": writer})
        return {"boot_ns": boot_clock_ns(), "writer": writer, "previous": previous}

    # --- events -----------------------------------------------------------------------------

    def _event(self, fields: Mapping[str, Any]) -> None:
        """Keep one of the relay's events for ``/r1`` and log it: ids, methods, verdicts and
        process facts, never text; a method or an id only in its bounded form
        (:func:`logged_fields`), whoever gave it."""
        at = format_time(utc_now())
        entry = {"at": at, **logged_fields(fields)}
        self.events.append(entry)
        self.log.info("relay event %s", json.dumps(entry, sort_keys=True, default=str))
        self._probe_write("event", fields, at=at)  # its line keeps the event's own time

    # --- probe mode's log (R3 12.5) ---------------------------------------------------------

    def _probe_write(
        self, record: str, fields: Mapping[str, Any], *, at: str | None = None
    ) -> None:
        probe_log = self._probe_log
        if probe_log is not None:
            probe_log.write(record, fields, at=at)

    def _probe_notification(
        self,
        connection: str,
        incarnation: str,
        sequence: int,
        method: str,
        params: Mapping[str, Any],
    ) -> None:
        """A notification on either connection, as ids, a status and its parameters' digest."""
        if self._probe_log is None:
            return
        self._probe_write(
            "message",
            {
                "kind": "notification",
                "connection": connection,
                "incarnation": incarnation,
                "sequence": sequence,
                "method": method,
                **message_fields(params),
                "params_digest": canonical_digest(params),
            },
        )

    def _probe_request(self, request: ServerRequest) -> None:
        """A server request on either connection, as its ids and its parameters' digest."""
        if self._probe_log is None:
            return
        fields = {
            "kind": "server_request",
            "connection": request.connection,
            "incarnation": request.incarnation,
            "sequence": request.sequence,
            "method": request.method,
            "rpc_request_id": request.request_id,
            "thread_id": request.thread_id,
            "turn_id": request.turn_id,
            "item_id": request.item_id,
            "approval_id": request.approval_id,
            "params_digest": request.params_digest,
            "declined": request.declined,
        }
        self._probe_write("message", {k: v for k, v in fields.items() if v is not None})

    # --- /r1/ -------------------------------------------------------------------------------

    def hello_document(self) -> dict[str, Any]:
        store = self.store
        link = self._link
        return {
            "boot_ns": boot_clock_ns(),
            "service": RELAY_SERVICE,
            "instance_id": store.instance_id,
            "epoch": self.epoch,
            "started_at": format_time(self.started_at or utc_now()),
            "codex_thread_id": self.codex_thread_id,
            "versions": {"relay": RELEASE, "codex": self._codex_version},
            "app_server": {
                "running": self._app_server.running,
                "connected": link is not None and link.connected,
                "connection_incarnation": None if link is None else link.incarnation,
            },
        }

    def lease(self, document: Mapping[str, Any]) -> dict[str, Any]:
        """The host's lease: refused if it names an earlier epoch of this relay (fenced)."""
        receiver = document.get("receiver_epoch")
        if receiver != self.epoch:
            raise RelayRefusalError(
                409,
                ErrorCode.EPOCH_SUPERSEDED,
                "The lease names another epoch of the relay; send hello again.",
            )
        authorization_epoch = document.get("authorization_epoch")
        host_instance = document.get("host_instance_id")
        if not isinstance(authorization_epoch, str) or not isinstance(host_instance, str):
            raise RelayRefusalError(
                400,
                ErrorCode.INVALID_REQUEST,
                "A lease needs authorization_epoch and host_instance_id.",
            )
        self._lease = {
            "authorization_epoch": authorization_epoch,
            "host_instance_id": host_instance,
            "at": format_time(utc_now()),
        }
        return {"boot_ns": boot_clock_ns(), "epoch": self.epoch, "accepted": True}

    def attestation(self, thread: str, digest: str, wait_seconds: float) -> dict[str, Any]:
        found: Attestation | None = self.ledger.find(thread, digest, wait_seconds)
        return {
            "boot_ns": boot_clock_ns(),
            "attestation": None if found is None else found.to_dict(),
        }

    def attestations(self, thread: str | None, limit: int) -> dict[str, Any]:
        entries: list[LedgerEntry] = self.ledger.entries(thread, limit)
        return {"boot_ns": boot_clock_ns(), "attestations": [entry.to_dict() for entry in entries]}

    def consume(self, attestation_id: str, document: Mapping[str, Any]) -> dict[str, Any]:
        bound_kind = document.get("bound_kind")
        bound_id = document.get("bound_id")
        if (
            not is_uuid(attestation_id)
            or not isinstance(bound_kind, str)
            or not isinstance(bound_id, str)
        ):
            raise RelayRefusalError(
                400,
                ErrorCode.INVALID_REQUEST,
                "A consumption report needs bound_kind and bound_id.",
            )
        try:
            entry = self.ledger.consume(attestation_id, bound_kind, bound_id)
        except LedgerError as exc:
            code = ErrorCode.ATTESTATION_MISSING if exc.status == 404 else ErrorCode.INVALID_REQUEST
            raise RelayRefusalError(exc.status, code, str(exc)) from None
        return {"boot_ns": boot_clock_ns(), "attestation": entry.to_dict()}

    # --- /r1/: the structured path (R3 7.1-7.3, 12.5) -------------------------------------

    @property
    def probe_mode(self) -> bool:
        """``serve --probe``: only then does ``/r1/probe/raw-answer`` exist (R3 12.5)."""
        return self.config.probe

    def status_document(self) -> dict[str, Any]:
        """The writer, the TUI, the app-server and its connections, the pending set's version
        and the feeds' last numbers; in probe mode also ``probe_setup``: the paths, process and
        versions the probe records as facts, the app-server's address (never its token) and the
        policy the relay's connection was answered."""
        tui, link, proxy, board = self._tui, self._link, self._proxy, self._board
        session = None if tui is None else tui.current_session()
        facts = None if session is None else session.facts
        document = {
            "boot_ns": boot_clock_ns(),
            "epoch": self.epoch,
            "probe": self.config.probe,
            "codex_thread_id": self.codex_thread_id,
            "writer": self._writer,
            "tui": {
                "running": tui is not None and tui.running,
                "pid": None if facts is None else facts.pid,
                "launches": 0 if tui is None else tui.launches,
            },
            "app_server": {
                "running": self._app_server.running,
                "pid": self._app_server.pid,
                "connected": link is not None and link.connected,
                "connection_incarnation": None if link is None else link.incarnation,
            },
            "tui_upstreams": [] if proxy is None else proxy.incarnations(),
            "pending_version": None if board is None else board.version,
            "feeds": {"notifications": self.notifications.last, "events": self.events.last},
        }
        if self.config.probe:
            document["probe_setup"] = self._probe_setup(link)
        return document

    def _probe_setup(self, link: AppServerLink | None) -> dict[str, Any]:
        config = self.config
        try:
            url: str | None = self._app_server.url if self._app_server.running else None
        except AppServerError:
            url = None
        return {
            "state_dir": str(config.state_dir),
            "log": str(probe_log_path(config.state_dir)),
            "store": str(config.store_path),
            "attach_socket": str(config.attach_socket_path),
            "tui_socket": str(config.tui_socket_path),
            "release_dir": str(Path(__file__).resolve().parent.parent),
            "relay_pid": os.getpid(),
            "codex_bin": config.codex_bin,
            "codex_version": self._codex_version,
            "release": RELEASE,
            "app_server_url": url,
            "policy": None if link is None else link.policy,
        }

    def notifications_page(self, after: int, limit: int, wait_seconds: float) -> dict[str, Any]:
        """Thread C's notifications after number *after* (a long-poll)."""
        page = self.notifications.page(after, limit=limit, wait_seconds=wait_seconds)
        return {"boot_ns": boot_clock_ns(), "epoch": self.epoch, **page}

    def events_page(self, after: int, limit: int, wait_seconds: float) -> dict[str, Any]:
        """The relay's events after number *after* (a long-poll)."""
        page = self.events.page(after, limit=limit, wait_seconds=wait_seconds)
        return {"boot_ns": boot_clock_ns(), "epoch": self.epoch, **page}

    def server_requests(self, version: int | None, wait_seconds: float) -> dict[str, Any]:
        """The pending set; with *version*, once its version differs (a long-poll)."""
        board = self.board
        view = board.view() if version is None else board.wait(version, wait_seconds)
        return {"boot_ns": boot_clock_ns(), "epoch": self.epoch, **view}

    def answer(self, occurrence_id: str, document: Mapping[str, Any]) -> dict[str, Any]:
        """An answer bound to *occurrence_id* (R3 7.2), through the guard: applied once per
        request id; the command's outcome."""
        if document.get("occurrence_id", occurrence_id) != occurrence_id:
            raise RelayRefusalError(
                400, ErrorCode.INVALID_REQUEST, "The answer names another occurrence than its path."
            )
        try:
            answer = Answer.from_body({**document, "occurrence_id": occurrence_id})
            record = self.guard.answer(answer)
        except AnswerRefusedError as refusal:
            raise _refusal(refusal) from None
        self._event(
            {
                "event": "answer",
                "request_id": record.request_id,
                "occurrence_id": occurrence_id,
                "state": record.state,
                "reason": record.reason,
            }
        )
        return {"boot_ns": boot_clock_ns(), "command": record.to_dict()}

    def rpc(self, document: Mapping[str, Any]) -> dict[str, Any]:
        """One call of ``/r1/rpc``'s allow-list (``thread_attachment``)."""
        answer = self.attachment.call(document)
        command = answer.get("command")
        if isinstance(command, dict):
            self._event(
                {
                    "event": "rpc_write",
                    "method": command["action"],
                    "request_id": command["request_id"],
                    "state": command["state"],
                    "reason": command["reason"],
                }
            )
        return {"boot_ns": boot_clock_ns(), **answer}

    def command(self, request_id: str) -> dict[str, Any]:
        """An outcome query (R3 6.10): the command recorded under *request_id*, an answer's or
        a write's."""
        if not is_uuid(request_id):
            raise RelayRefusalError(
                400, ErrorCode.INVALID_REQUEST, "A request id is a canonical UUID."
            )
        record = self.attachment.command(request_id)
        if record is None:
            raise RelayRefusalError(
                404, ErrorCode.REQUEST_NOT_FOUND, "The relay recorded no command under this id."
            )
        return {"boot_ns": boot_clock_ns(), "command": record.to_dict()}

    def raw_answer(self, document: Mapping[str, Any]) -> dict[str, Any]:
        """``serve --probe`` only (R3 12.5's identical successors): send an answer as it
        is on the named connection, around the guard and its ledger. The event records its ids
        and the result's digest."""
        if not self.config.probe:
            raise RelayRefusalError(404, ErrorCode.INVALID_REQUEST, "Unknown route.")
        connection = document.get("connection")
        incarnation = document.get("incarnation")
        rpc_request_id = document.get("rpc_request_id")
        result = document.get("result")
        if (
            connection not in (RELAY_CONNECTION, TUI_CONNECTION)
            or not isinstance(incarnation, str)
            or not is_request_id(rpc_request_id)
            or not isinstance(result, dict)
        ):
            raise RelayRefusalError(
                400,
                ErrorCode.INVALID_REQUEST,
                "A raw answer names its connection (relay or tui), incarnation, rpc_request_id "
                "and result.",
            )
        try:
            if connection == RELAY_CONNECTION:
                self.link.send_raw(
                    {"id": rpc_request_id, "result": result}, incarnation=incarnation
                )
            else:
                self.proxy.respond(incarnation, rpc_request_id, result=result)
        except StaleConnectionError:
            raise RelayRefusalError(
                409, ErrorCode.STALE_REQUEST, "That connection has ended; nothing was sent."
            ) from None
        except AppServerLinkError as exc:
            raise RelayRefusalError(
                503,
                ErrorCode.RELAY_UNREACHABLE,
                f"The raw answer may or may not have left ({exc}).",
            ) from None
        self._event(
            {
                "event": "raw_answer_sent",
                "connection": connection,
                "incarnation": incarnation,
                "rpc_request_id": rpc_request_id,
                "result_digest": canonical_digest(result),
            }
        )
        return {
            "boot_ns": boot_clock_ns(),
            "sent": True,
            "connection": connection,
            "incarnation": incarnation,
        }

    # --- /r1/terminals: the TUI as a terminal (R3 6.1, 6.6, 6.10) ----------------------------

    def terminals_document(self) -> dict[str, Any]:
        """The TUI's terminals: its current launch (running, or just ended) and the one before,
        each with its facts, and what the host derives their status from: the writer, whether
        the TUI restarts, how many launches there were and the app-server's state."""
        tui, link = self._tui, self._link
        return {
            "boot_ns": boot_clock_ns(),
            "epoch": self.epoch,
            "writer": self._writer,
            "restarts": tui is not None and tui.restarts,
            "launches": 0 if tui is None else tui.launches,
            "app_server": {
                "running": self._app_server.running,
                "connected": link is not None and link.connected,
            },
            "terminals": [] if tui is None else [launch.document() for launch in tui.terminals()],
        }

    def terminal_output(self, terminal_id: str, offset: int, wait_seconds: float) -> dict[str, Any]:
        """The terminal's output from *offset* (R3 6.1), after waiting up to *wait_seconds* for
        a byte at or after it, at most 256 KiB, with the terminal's facts. An expired offset
        gets the screen model's snapshot and the offset it reproduces, taken together under the
        ring's lock, and no bytes, so the snapshot and the bytes from there reproduce the
        terminal; once the model has failed no snapshot matches the bytes, ``410
        cursor_expired``. An offset past the end is ``400``, since no read gave it."""
        launch = self._terminal(terminal_id)
        ring = launch.session.ring
        end = ring.end
        if offset > end:
            raise RelayRefusalError(
                400,
                ErrorCode.INVALID_REQUEST,
                f"The offset {offset} is past the end of terminal {terminal_id}'s output "
                f"({end}); no read gave it.",
            )
        if wait_seconds > 0:
            ring.wait(offset, wait_seconds)
        screen: dict[str, Any] | None = None
        with ring.locked():
            read = ring.read(offset, TERMINAL_READ_LIMIT)
            if read.gap:
                shown = launch.screen()
                if shown is None:
                    raise RelayRefusalError(
                        410,
                        ErrorCode.CURSOR_EXPIRED,
                        f"The offset {offset} of terminal {terminal_id} has expired, and its "
                        "screen model has failed, so no snapshot covers what was missed; read "
                        f"on from {read.earliest}.",
                    )
                screen = _screen_state(terminal_id, shown, utc_now())
                read = RingRead(b"", shown.offset, shown.offset, ring.earliest, True, ring.ended)
        return {
            "boot_ns": boot_clock_ns(),
            "terminal_id": terminal_id,
            "data": encode_base64(read.data),
            "offset": read.offset,
            "next_offset": read.next_offset,
            "earliest_offset": read.earliest,
            "gap": read.gap,
            "ended": read.ended,
            "screen": screen,
            "terminal": launch.document(),
        }

    def terminal_screen(self, terminal_id: str) -> dict[str, Any]:
        """The terminal's screen: the model's snapshot and the offset it reproduces (R3 6.1);
        ``409 terminal_unavailable`` once the model has failed."""
        launch = self._terminal(terminal_id)
        shown = launch.screen()
        if shown is None:
            raise RelayRefusalError(
                409,
                ErrorCode.TERMINAL_UNAVAILABLE,
                f"The screen model of terminal {terminal_id} has failed, so no snapshot "
                "matches its output.",
            )
        return {"boot_ns": boot_clock_ns(), **_screen_state(terminal_id, shown, utc_now())}

    def terminal_input(self, terminal_id: str, document: Mapping[str, Any]) -> dict[str, Any]:
        """The host's input for the terminal *terminal_id* (R3 6.6): ``{request_id, data,
        recorded_at, pending_version}``, ``data`` in canonical base64. Its bytes go in through
        the TUI's arbiter (:meth:`RelayTui.write_input`); the command's record, with the bytes
        accepted and discarded (:meth:`_terminal_command`)."""
        request_id, recorded_at, pending_version = _command_fields(document, INPUT_KEYS)
        try:
            data = decode_base64(document["data"], "The input's data")
        except ValueError as exc:
            raise RelayRefusalError(400, ErrorCode.INVALID_REQUEST, f"{exc}.") from None
        if not data:
            raise RelayRefusalError(
                400, ErrorCode.INVALID_REQUEST, "A terminal's input has at least one byte."
            )
        digest = canonical_digest(
            {
                "terminal_id": terminal_id,
                "sha256": hashlib.sha256(data).hexdigest(),
                "bytes": len(data),
            }
        )
        command = _TerminalCommand(
            request_id, TERMINAL_INPUT_ACTION, digest, recorded_at, pending_version
        )

        def apply(admit: Callable[[], str | None], begin: Callable[[], None]) -> TuiWrite:
            return self.tui.write_input(terminal_id, data, admit=admit, begin=begin)

        def outcome(write: TuiWrite) -> tuple[str, str | None, dict[str, Any]]:
            result: dict[str, Any] = {
                "terminal_id": terminal_id,
                "total_bytes": write.total_bytes,
                "accepted_bytes": write.accepted_bytes,
                "discarded_bytes": write.discarded_bytes,
            }
            if write.reason is None:
                return APPLIED, None, result
            if write.accepted_bytes == 0:
                return NOT_APPLIED, write.reason, result
            return APPLIED, None, {**result, "discard_reason": write.reason}

        return self._terminal_command(command, apply, outcome)

    def terminal_resize(self, terminal_id: str, document: Mapping[str, Any]) -> dict[str, Any]:
        """The host's resize of the terminal *terminal_id* (R3 6.6): ``{request_id, rows, cols,
        recorded_at, pending_version}``, through the TUI's arbiter
        (:meth:`RelayTui.resize_terminal`); one that applied holds for the TUI's next launches
        too. The command's record (:meth:`_terminal_command`)."""
        request_id, recorded_at, pending_version = _command_fields(document, RESIZE_KEYS)
        rows, cols = _window_fields(document)
        digest = canonical_digest({"terminal_id": terminal_id, "rows": rows, "cols": cols})
        command = _TerminalCommand(
            request_id, TERMINAL_RESIZE_ACTION, digest, recorded_at, pending_version
        )
        result: dict[str, Any] = {"terminal_id": terminal_id, "rows": rows, "cols": cols}

        def apply(admit: Callable[[], str | None], begin: Callable[[], None]) -> TuiWrite:
            return self.tui.resize_terminal(terminal_id, rows, cols, admit=admit, begin=begin)

        def outcome(write: TuiWrite) -> tuple[str, str | None, dict[str, Any]]:
            if write.reason is None:
                return APPLIED, None, result
            return NOT_APPLIED, write.reason, result

        return self._terminal_command(command, apply, outcome)

    def _terminal_command(
        self,
        command: _TerminalCommand,
        apply: Callable[[Callable[[], str | None], Callable[[], None]], TuiWrite],
        outcome: Callable[[TuiWrite], tuple[str, str | None, dict[str, Any]]],
    ) -> dict[str, Any]:
        """Run a terminal command (R3 6.6, 6.10), one at a time, so a copy waits for its first.
        A request id recorded before answers with its record when the action and the digest
        are the same, else ``409 request_id_conflict``. Then *apply* goes through the TUI's
        arbiter, which refuses for the size, then for the admission (:meth:`_admission`), then
        unless the terminal is the current launch and runs, and records the intent before the
        first byte. A refusal is recorded ``not_applied`` in one transaction, so the outcome
        query answers it too; a command that began is settled as *outcome* says. A store
        failure before the intent answers ``503 storage_unavailable`` and nothing is written;
        one at the settlement is logged, and the command answered as recorded."""
        store = self.store
        with self._terminal_commands:
            existing = self._stored_command(store, command.request_id)
            if existing is not None:
                record = _repeated_command(existing, command)
                return {"boot_ns": boot_clock_ns(), "command": record.to_dict()}

            def admit() -> str | None:
                return self._admission(command)

            def begin() -> None:
                store.insert_command(command.request_id, command.action, command.digest, utc_now())

            try:
                write = apply(admit, begin)
            except RecordExistsError:  # recorded meanwhile on another path, such as /r1/rpc
                record = _repeated_command(
                    self._recorded_command(store, command.request_id), command
                )
                return {"boot_ns": boot_clock_ns(), "command": record.to_dict()}
            except RelayStoreError as exc:
                raise RelayRefusalError(
                    503,
                    ErrorCode.STORAGE_UNAVAILABLE,
                    f"The relay cannot record the command ({exc}); nothing was written.",
                ) from None
            state, reason, result = outcome(write)
            if write.begun:
                record = self._settled_command(store, command.request_id, state, reason, result)
            else:
                record = self._refused_command(store, command, reason, result)
        return {"boot_ns": boot_clock_ns(), "command": record.to_dict()}

    def _admission(self, command: _TerminalCommand) -> str | None:
        """Why *command* may no longer apply (R3 6.6): ``window_passed`` once ten seconds have
        passed since the host recorded it, by the relay's clock; then ``stale_pending`` when it
        was shown a pending set other than the current one. ``None`` while it may apply."""
        if utc_now() >= command.recorded_at + timedelta(seconds=WINDOW_SECONDS):
            return WINDOW_PASSED
        version = command.pending_version
        if version is not None and version != self.board.version:
            return ErrorCode.STALE_PENDING.value
        return None

    def _terminal(self, terminal_id: str) -> TuiLaunch:
        """The current launch or the one before, by id; else ``404``."""
        launch = self.tui.terminal(terminal_id)
        if launch is None:
            raise RelayRefusalError(
                404,
                ErrorCode.INVALID_REQUEST,
                f"No terminal with id {terminal_id} has output here.",
            )
        return launch

    def _stored_command(self, store: RelayStore, request_id: str) -> CommandRecord | None:
        """The command recorded under *request_id*, if any; ``503`` if the store fails."""
        try:
            return store.command(request_id)
        except RelayStoreError as exc:
            raise RelayRefusalError(
                503, ErrorCode.STORAGE_UNAVAILABLE, f"The relay cannot read its store ({exc})."
            ) from None

    def _recorded_command(self, store: RelayStore, request_id: str) -> CommandRecord:
        """The command recorded under *request_id*; ``503`` if it cannot be read."""
        found = self._stored_command(store, request_id)
        if found is None:
            raise RelayRefusalError(
                503,
                ErrorCode.STORAGE_UNAVAILABLE,
                "The relay cannot read the command it recorded.",
            )
        return found

    def _refused_command(
        self,
        store: RelayStore,
        command: _TerminalCommand,
        reason: str | None,
        result: dict[str, Any],
    ) -> CommandRecord:
        """Record *command* refused before its intent: inserted and settled ``not_applied`` in
        one transaction. Recorded meanwhile on another path, the recorded command answers, as
        a copy's would."""
        now = utc_now()
        try:
            with store.transaction():
                store.insert_command(command.request_id, command.action, command.digest, now)
                store.settle_command(
                    command.request_id, NOT_APPLIED, now, reason=reason, result=result
                )
        except RecordExistsError:
            return _repeated_command(self._recorded_command(store, command.request_id), command)
        except RelayStoreError as exc:
            raise RelayRefusalError(
                503,
                ErrorCode.STORAGE_UNAVAILABLE,
                f"The relay cannot record the refusal ({exc}).",
            ) from None
        return self._recorded_command(store, command.request_id)

    def _settled_command(
        self,
        store: RelayStore,
        request_id: str,
        state: str,
        reason: str | None,
        result: dict[str, Any],
    ) -> CommandRecord:
        """Settle a terminal command whose intent is recorded; a store failure is logged, and
        the command answered as recorded (``intended``)."""
        try:
            store.settle_command(request_id, state, utc_now(), reason=reason, result=result)
        except RelayStoreError:
            self.log.exception(
                "the outcome of terminal command %s (%s) was not recorded", request_id, state
            )
        return self._recorded_command(store, request_id)


class _ProxyEvents:
    """What the TUI proxy reports, as the relay takes it (``tui_proxy.ProxyObserver``): each
    upstream is a connection of kind ``tui`` to the relay's app-server."""

    def __init__(self, service: RelayService) -> None:
        self._service = service

    def upstream_opened(self, incarnation: str, pid: int) -> None:
        service = self._service
        service.board.begin_connection(
            incarnation, TUI_CONNECTION, service.epoch, service.app_server_pid
        )

    def upstream_closed(self, incarnation: str) -> None:
        self._service.board.end_connection(incarnation)

    def server_request(self, request: ServerRequest) -> None:
        self._service._probe_request(request)
        self._service.board.add(request)

    def notification(
        self, incarnation: str, sequence: int, method: str, params: Mapping[str, Any]
    ) -> None:
        service = self._service
        try:
            service.board.on_notification(incarnation, sequence, method, params)
        finally:
            service._probe_notification(TUI_CONNECTION, incarnation, sequence, method, params)

    def interrupt_requested(self, thread_id: str, turn_id: str) -> None:
        self._service.board.interrupt_requested(thread_id, turn_id)

    def interrupt_withdrawn(self, thread_id: str, turn_id: str) -> None:
        self._service.board.interrupt_withdrawn(thread_id, turn_id)

    def event(self, fields: Mapping[str, Any]) -> None:
        self._service._event(fields)


class _TuiEvents:
    """The TUI's starts and ends, as the relay takes them (``app_server_process.TuiObserver``):
    the proxy admits the started process and nothing else, and the store records both."""

    def __init__(self, service: RelayService) -> None:
        self._service = service

    def tui_started(self, facts: PtyProcess) -> None:
        self._service._tui_started(facts)

    def tui_ended(self, facts: PtyProcess, status: int | None, reason: str) -> None:
        self._service._tui_ended(facts, status, reason)


def _started(part: _T | None) -> _T:
    if part is None:
        raise RuntimeError("the relay is not started")
    return part


def _refusal(refusal: AnswerRefusedError) -> RelayRefusalError:
    """``/r1/``'s refusal of an answer the guard refused: its code, with that code's status."""
    return RelayRefusalError(refusal.code.http_status or 400, refusal.code, str(refusal))


def _end_process(pid: int, start_time: int) -> None:
    """``SIGTERM``, then ``SIGKILL``, each with a grace period, while *pid* is still the
    process that started at *start_time*."""
    for stop_signal in (signal.SIGTERM, signal.SIGKILL):
        if not process_running(pid, start_time):
            return
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, stop_signal)
        deadline = time.monotonic() + SURVIVOR_GRACE_SECONDS
        while time.monotonic() < deadline and process_running(pid, start_time):
            time.sleep(0.05)
    if process_running(pid, start_time):
        LOG.error("the TUI of the relay's earlier life (pid %s) still runs after SIGKILL", pid)


def _command_fields(
    document: Mapping[str, Any], keys: frozenset[str]
) -> tuple[str, datetime, int | None]:
    """A terminal command's request id, the time the host recorded it and the pending set's
    version it was shown (or ``None``), from a body with exactly *keys* and, beside them, at
    most the clock stamp each host command carries (D29): an object, not read, as host and
    relay share one machine in R3. Raises :class:`RelayRefusalError` (``400``), and nothing is
    recorded."""
    if set(document) - {"clock"} != keys:
        raise RelayRefusalError(
            400,
            ErrorCode.INVALID_REQUEST,
            f"A terminal command has exactly the keys {', '.join(sorted(keys))}, and at most "
            "the host's clock stamp beside them.",
        )
    if not isinstance(document.get("clock", {}), dict):
        raise RelayRefusalError(
            400, ErrorCode.INVALID_REQUEST, "A terminal command's clock stamp is an object."
        )
    request_id = document["request_id"]
    if not is_uuid(request_id):
        raise RelayRefusalError(400, ErrorCode.INVALID_REQUEST, "A request id is a canonical UUID.")
    try:
        recorded_at = parse_time(document["recorded_at"], "The command's recorded_at")
    except ValueError as exc:
        raise RelayRefusalError(400, ErrorCode.INVALID_REQUEST, f"{exc}.") from None
    version = document["pending_version"]
    if version is not None and (not _integer(version) or version < 0):
        raise RelayRefusalError(
            400, ErrorCode.INVALID_REQUEST, "A pending version is a non-negative integer or null."
        )
    return str(request_id), recorded_at, version


def _window_fields(document: Mapping[str, Any]) -> tuple[int, int]:
    """A resize's rows and columns: integers within the terminals' bounds; raises
    :class:`RelayRefusalError` (``400``), and nothing is recorded."""
    rows, cols = document["rows"], document["cols"]
    if not _integer(rows) or not _integer(cols):
        raise RelayRefusalError(
            400, ErrorCode.INVALID_REQUEST, "A resize's rows and cols are integers."
        )
    try:
        check_window_size(rows, cols)
    except ValueError as exc:
        raise RelayRefusalError(400, ErrorCode.INVALID_REQUEST, f"A resize's {exc}.") from None
    return rows, cols


def _integer(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _repeated_command(existing: CommandRecord, command: _TerminalCommand) -> CommandRecord:
    """A retry returns the recorded outcome; another command under the same id is refused."""
    if existing.action != command.action or existing.payload_digest != command.digest:
        raise RelayRefusalError(
            409,
            ErrorCode.REQUEST_ID_CONFLICT,
            "This request id was used before for another command.",
        )
    return existing


def _screen_state(terminal_id: str, screen: TuiScreen, taken_at: datetime) -> dict[str, Any]:
    """*screen* in the host's ``ScreenState`` form."""
    return {
        "terminal_id": terminal_id,
        "offset": screen.offset,
        "data": encode_base64(screen.snapshot.data),
        "rows": screen.rows,
        "cols": screen.cols,
        "taken_at": format_time(taken_at),
    }
