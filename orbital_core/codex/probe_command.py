"""``orbital-codex probe``: F-C's probe client on the relay's structured path (plan R3 7.1-7.3,
12.5).

It runs beside ``orbital-codex serve --probe``, as the relay's user, and calls ``/r1`` as the
app will through the host: each request signed with the relay key, each answer verified with
it, never through a proxy. The key comes from ``ORBITAL_RELAY_KEY``, entered in the shell that
runs the probe and removed from its environment at once (D18); the relay's address from
``ORBITAL_RELAY_BIND`` (default: ``eth0``'s address) and ``ORBITAL_RELAY_PORT`` (``8768``); the
probe state from ``ORBITAL_CODEX_PROBE_STATE_DIR``. It refuses a relay that is not in probe mode,
or whose probe state is another directory.

Commands (each one exchange or a few, except ``follow``):

- ``status``: the relay's status, as JSON.
- ``follow``: thread C's notifications, the relay's events and the pending set as they come,
  until Ctrl-C: turns and items with their statuses, the agent's text as it streams, and each
  server request with what it asks. On the screen only.
- ``say TEXT``: a turn on thread C (``turn/start``), sent once under its request id.
- ``pending``: the pending server requests, with what each asks and its occurrence.
- ``answer OCCURRENCE (DECISION | --result JSON)``: an answer bound to that occurrence (R3 7.2).
- ``hold OCCURRENCE (DECISION | --result JSON)``: build that answer and keep it unsent under a
  hold id, for F-C's identical successors. ``release HOLD`` sends it through the relay (once
  its occurrence is resolved, the relay refuses it, ``stale_request``); ``raw HOLD`` sends its
  result as it is on the occurrence's connection, around the guard (``/r1/probe/raw-answer``).
- ``interrupt [--turn TURN]``: ``turn/interrupt`` of TURN, by default of the turn in progress.
- ``read``: ``thread/read`` with its turns: each turn's and item's id, type and status.
- ``handoff tui|probe``: the writer handoff (R3 7.3).
- ``command REQUEST_ID``: the recorded outcome of an answer or a write (R3 6.10).
- ``facts``: what K10's and OD-9's verdicts are read against (R3 12.5): the users; the relay's
  process and its parent (the supervisor); the owners and modes of the release copy, the state
  directory, the store, the sockets, the probe log and the Codex CLI, and whether this user may
  write each; the sysctls G-9b and G-9e name; the app-server's address and the policy in force.

``--json`` prints the relay's answers as JSON. Every command but ``status``, ``follow`` and
``pending`` adds a record to the probe log (``<probe state>/probe-log.jsonl``, which the relay
writes too): what it sent and what it got, as ids, states, codes and digests, never text.
Holds are kept in ``<probe state>/holds/`` (``0700``; a looser mode is set back), one
``0600`` file each.
"""

from __future__ import annotations

import argparse
import contextlib
import http.client
import json
import os
import pwd
import secrets
import shutil
import stat
import sys
import threading
import uuid
from collections.abc import Callable, Iterator, Mapping, MutableMapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import quote, urlencode

from orbital_core.bridges.auth.message_authenticator import MessageAuthenticator
from orbital_core.bridges.auth.shared_key import SharedKey
from orbital_core.bridges.auth.utils import NONCE_HEADER
from orbital_core.bridges.models.utils import format_time, is_uuid, utc_now
from orbital_core.bridges.utils import (
    JSON_CONTENT_TYPE,
    SERVICE_NAME,
    decode_json_object,
    env_int,
    env_text,
    interface_address,
)
from orbital_core.codex.app_server_link import canonical_digest
from orbital_core.codex.approval_guard import check_result, decision_of
from orbital_core.codex.relay_config import (
    DEFAULT_INTERFACE,
    DEFAULT_PORT,
    KEY_VARIABLE,
    probe_state_dir,
)
from orbital_core.codex.relay_request_handler import (
    ANSWER,
    RELAY_COMMANDS_PATH,
    RELAY_EVENTS_PATH,
    RELAY_HANDOFF_PATH,
    RELAY_NOTIFICATIONS_PATH,
    RELAY_RAW_ANSWER_PATH,
    RELAY_RPC_PATH,
    RELAY_SERVER_REQUESTS_PATH,
    RELAY_STATUS_PATH,
)
from orbital_core.codex.relay_service import ProbeLog, logged_id, logged_word, probe_log_path

EXIT_SUCCEEDED = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
MAX_REPLY_BYTES = 8 * 1024 * 1024
MAX_HOLD_BYTES = 1024 * 1024
CALL_TIMEOUT_SECONDS = 30.0
FOLLOW_WAIT_MS = 10_000
RETRY_SECONDS = 1.0
CONTROLLER = "orbital-codex probe"
HOLDS_DIR = "holds"
SYSCTLS = ("dev.tty.legacy_tiocsti", "kernel.yama.ptrace_scope")
WRITERS = ("tui", "probe")
# Notifications follow does not show: streams of reasoning, plans, diffs and usage
QUIET_PREFIXES = (
    "item/reasoning/",
    "item/commandExecution/outputDelta",
    "item/fileChange/outputDelta",
    "item/plan/",
    "turn/diff/",
    "turn/plan/",
    "thread/tokenUsage/",
    "account/",
)


class ProbeError(Exception):
    """The relay cannot be reached, its answer cannot be trusted, or the probe refuses."""


@dataclass(frozen=True, slots=True)
class Reply:
    """A verified answer of the relay."""

    status: int
    document: dict[str, Any]


class RelayClient:
    """One signed exchange at a time with the relay's ``/r1`` (the host's link client's
    protocol: the request signed with the relay key, the answer verified with it)."""

    def __init__(
        self, host: str, port: int, key: SharedKey, *, timeout_seconds: float = CALL_TIMEOUT_SECONDS
    ) -> None:
        self.host = host
        self.port = port
        self._authenticator = MessageAuthenticator(key)
        self._timeout = timeout_seconds

    def call(
        self,
        method: str,
        path: str,
        document: Mapping[str, Any] | None = None,
        *,
        timeout_seconds: float | None = None,
    ) -> Reply:
        """Send ``method path`` with *document*; the verified answer, or :class:`ProbeError`."""
        body = b"" if document is None else _json_bytes(document)
        headers = self._authenticator.sign_request(method, path, body)
        nonce = headers[NONCE_HEADER]
        headers["User-Agent"] = f"{SERVICE_NAME}-probe"
        headers["Accept"] = "application/json"
        if method == "POST":
            headers["Content-Type"] = JSON_CONTENT_TYPE
        timeout = self._timeout if timeout_seconds is None else timeout_seconds
        connection = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        try:
            connection.request(
                method, path, body=body if method == "POST" else None, headers=headers
            )
            response = connection.getresponse()
            raw = response.read(MAX_REPLY_BYTES + 1)
            reply_headers = dict(response.getheaders())
            status = response.status
        except (OSError, http.client.HTTPException) as exc:
            raise ProbeError(
                f"the relay at {self.host}:{self.port} is unreachable ({exc})"
            ) from None
        finally:
            connection.close()
        if len(raw) > MAX_REPLY_BYTES:
            raise ProbeError("the relay answered more than the probe reads")
        if not self._authenticator.verify_response(method, path, nonce, status, raw, reply_headers):
            raise ProbeError(f"the relay's answer to {method} {path} is not verified")
        try:
            return Reply(status, decode_json_object(raw))
        except ValueError as exc:
            raise ProbeError(f"the relay's answer is not a JSON object ({exc})") from None


@dataclass(frozen=True, slots=True)
class ProbeSettings:
    """Where the relay is, its key, and the probe state."""

    key: SharedKey
    host: str
    port: int
    state_dir: Path

    @classmethod
    def from_env(cls, env: MutableMapping[str, str]) -> ProbeSettings:
        """From the environment, removing the key from it at once (D18); raises
        ``ValueError`` naming the variable."""
        key_text = env.pop(KEY_VARIABLE, "").strip()
        if not key_text:
            raise ValueError(
                f"{KEY_VARIABLE} is not set; enter the relay key in this shell "
                f"(read -rs {KEY_VARIABLE}; export {KEY_VARIABLE})"
            )
        try:
            key = SharedKey.from_text(key_text)
        except ValueError as exc:
            raise ValueError(f"{KEY_VARIABLE} is invalid: {exc}") from None
        state_dir = probe_state_dir(env)
        host = env_text(env, "ORBITAL_RELAY_BIND", "")
        if not host:
            found = interface_address(DEFAULT_INTERFACE)
            if found is None:
                raise ValueError(
                    f"{DEFAULT_INTERFACE} has no address; set ORBITAL_RELAY_BIND to the relay's"
                )
            host = found
        return cls(key, host, env_int(env, "ORBITAL_RELAY_PORT", DEFAULT_PORT), state_dir)


class Probe:
    """The probe's commands against one relay in probe mode; :meth:`check` first."""

    def __init__(
        self,
        settings: ProbeSettings,
        client: RelayClient,
        *,
        out: TextIO,
        errors: TextIO,
        as_json: bool = False,
    ) -> None:
        self.settings = settings
        self.client = client
        self.out = out
        self.errors = errors
        self.as_json = as_json
        self.status: dict[str, Any] = {}
        self._log: ProbeLog | None = None
        self._log_tried = False
        self._print = threading.Lock()
        self._streaming = False

    # --- the relay --------------------------------------------------------------------------

    def check(self) -> dict[str, Any]:
        """The relay's status, once it is shown to be the probe relay of this state."""
        reply = self.client.call("GET", RELAY_STATUS_PATH)
        if reply.status != 200:
            raise ProbeError(f"the relay's status: {_refusal_text(reply)}")
        document = reply.document
        if document.get("probe") is not True:
            raise ProbeError(
                "the relay is not in probe mode (orbital-codex serve --probe); the probe refuses it"
            )
        setup = document.get("probe_setup")
        found = setup.get("state_dir") if isinstance(setup, dict) else None
        if not isinstance(found, str) or not _same_path(found, self.settings.state_dir):
            raise ProbeError(
                f"the relay's probe state is {found}, not {self.settings.state_dir}; "
                "check ORBITAL_CODEX_PROBE_STATE_DIR and ORBITAL_RELAY_PORT"
            )
        self.status = document
        return document

    @property
    def setup(self) -> dict[str, Any]:
        found = self.status.get("probe_setup")
        return found if isinstance(found, dict) else {}

    # --- commands ---------------------------------------------------------------------------

    def status_command(self) -> int:
        self._json(self.status)
        return EXIT_SUCCEEDED

    def say(self, text: str, request_id: str | None = None) -> int:
        request_id = _request_id(request_id)
        items = [{"type": "text", "text": text, "text_elements": []}]
        body = {"method": "turn/start", "request_id": request_id, "params": {"input": items}}
        reply = self._call(
            "say",
            "POST",
            RELAY_RPC_PATH,
            body,
            method="turn/start",
            request_id=request_id,
            input_digest=canonical_digest(items),
        )
        return self._command_outcome(reply)

    def interrupt(self, turn_id: str | None = None, request_id: str | None = None) -> int:
        if turn_id is None:
            turn_id, unknown = self._turn_in_progress()
            if unknown is not None:
                self._say_error(
                    f"the turn in progress is unknown: {unknown}; name it with --turn (say's "
                    "outcome and follow show each turn's id)"
                )
                return EXIT_FAILED
            if turn_id is None:
                self._say_error("no turn is in progress on the thread; name one with --turn")
                return EXIT_FAILED
        request_id = _request_id(request_id)
        body = {
            "method": "turn/interrupt",
            "request_id": request_id,
            "params": {"turnId": turn_id},
        }
        reply = self._call(
            "interrupt",
            "POST",
            RELAY_RPC_PATH,
            body,
            method="turn/interrupt",
            request_id=request_id,
            turn_id=turn_id,
        )
        return self._command_outcome(reply)

    def read(self) -> int:
        body = {"method": "thread/read", "params": {"includeTurns": True}}
        reply = self.client.call("POST", RELAY_RPC_PATH, body)
        result = reply.document.get("result") if reply.status == 200 else None
        thread = result.get("thread") if isinstance(result, dict) else None
        turns = thread.get("turns") if isinstance(thread, dict) else None
        rpc_error = reply.document.get("rpc_error")
        self._record(
            "call",
            command="read",
            http_method="POST",
            path=RELAY_RPC_PATH,
            method="thread/read",
            status=reply.status,
            code=_error_code(reply.document),
            rpc_error_code=rpc_error.get("code") if isinstance(rpc_error, dict) else None,
            thread_id=logged_id(thread.get("id")) if isinstance(thread, dict) else None,
            turns=turns_summary(turns),
        )
        if self.as_json:
            self._json(reply.document)
        elif reply.status != 200:
            self._say_error(_refusal_text(reply))
        elif isinstance(rpc_error, dict):
            self._say_error(_rpc_error_text(rpc_error))
        else:
            for line in turns_lines(turns):
                self._line(line)
        return EXIT_SUCCEEDED if reply.status == 200 and rpc_error is None else EXIT_FAILED

    def pending(self) -> int:
        view = self._pending_view()
        if self.as_json:
            self._json(view)
            return EXIT_SUCCEEDED
        entries = list(_pending_entries(view))
        self._line(f"pending set version {view.get('version')}: {len(entries)} request(s)")
        for entry in entries:
            for line in request_lines(entry):
                self._line(line)
        return EXIT_SUCCEEDED

    def answer(
        self,
        occurrence_id: str,
        decision: str | None,
        result_text: str | None,
        request_id: str | None = None,
    ) -> int:
        view = self._pending_view()
        entry = _find(view, occurrence_id)
        if entry is None:
            self._say_error(f"{occurrence_id} is not pending (orbital-codex probe pending)")
            return EXIT_FAILED
        result = self._result(entry, decision, result_text)
        if result is None:
            return EXIT_USAGE
        body = answer_body(entry, result, _request_id(request_id), view.get("version"))
        return self._send_answer("answer", entry, body)

    def hold(self, occurrence_id: str, decision: str | None, result_text: str | None) -> int:
        view = self._pending_view()
        entry = _find(view, occurrence_id)
        if entry is None:
            self._say_error(f"{occurrence_id} is not pending (orbital-codex probe pending)")
            return EXIT_FAILED
        result = self._result(entry, decision, result_text)
        if result is None:
            return EXIT_USAGE
        # No pending version: released later, the answer is judged by its occurrence alone
        body = answer_body(entry, result, str(uuid.uuid4()), None)
        held = {
            "held_at": format_time(utc_now()),
            "relay_epoch": self.status.get("epoch"),
            "connection": entry.get("connection"),
            "incarnation": entry.get("connection_incarnation"),
            "sequence": entry.get("sequence"),
            "method": entry.get("method"),
            "body": body,
        }
        hold_id = self._save_hold(held)
        self._record(
            "hold",
            hold_id=hold_id,
            occurrence_id=occurrence_id,
            request_id=body["request_id"],
            rpc_request_id=body["rpc_request_id"],
            method=entry.get("method"),
            decision=decision_of(str(entry.get("method")), result),
            result_digest=canonical_digest(result),
        )
        if self.as_json:
            self._json({"hold_id": hold_id, **held})
        else:
            self._line(
                f"held {hold_id}: the answer to {occurrence_id} ({entry.get('method')}), "
                f"request id {body['request_id']}"
            )
            self._line(f"  send it later: orbital-codex probe release {hold_id}")
            self._line(f"  or around the guard: orbital-codex probe raw {hold_id}")
        return EXIT_SUCCEEDED

    def release(self, hold_id: str) -> int:
        held = self._load_hold(hold_id)
        body = held["body"]
        entry = {
            "occurrence_id": body["occurrence_id"],
            "connection_incarnation": held["incarnation"],
            "sequence": held["sequence"],
            "method": held["method"],
        }
        return self._send_answer("release", entry, body, hold_id=hold_id)

    def raw(self, hold_id: str) -> int:
        held = self._load_hold(hold_id)
        body = held["body"]
        document = {
            "connection": held["connection"],
            "incarnation": held["incarnation"],
            "rpc_request_id": body["rpc_request_id"],
            "result": body["result"],
        }
        reply = self._call(
            "raw",
            "POST",
            RELAY_RAW_ANSWER_PATH,
            document,
            hold_id=hold_id,
            occurrence_id=body["occurrence_id"],
            connection=held["connection"],
            incarnation=held["incarnation"],
            rpc_request_id=body["rpc_request_id"],
            result_digest=canonical_digest(body["result"]),
        )
        if self.as_json:
            self._json(reply.document)
        elif reply.status == 200:
            self._line(
                f"sent around the guard on the {held['connection']} connection "
                f"{held['incarnation']}: id {body['rpc_request_id']!r}; check orbital-codex "
                "probe read and follow for whether the app-server applied it"
            )
        else:
            self._say_error(_refusal_text(reply))
        return EXIT_SUCCEEDED if reply.status == 200 else EXIT_FAILED

    def handoff(self, writer: str) -> int:
        reply = self._call("handoff", "POST", RELAY_HANDOFF_PATH, {"writer": writer}, to=writer)
        if self.as_json:
            self._json(reply.document)
        elif reply.status == 200:
            document = reply.document
            self._line(f"writer: {document.get('previous')} -> {document.get('writer')}")
        else:
            self._say_error(_refusal_text(reply))
        return EXIT_SUCCEEDED if reply.status == 200 else EXIT_FAILED

    def command(self, request_id: str) -> int:
        request_id = _request_id(request_id)  # the relay keeps commands by canonical UUID
        path = f"{RELAY_COMMANDS_PATH}/{quote(request_id, safe='')}"
        reply = self._call("command", "GET", path, None, request_id=request_id)
        return self._command_outcome(reply, applied_only=False)

    def facts(self) -> int:
        found = gather_facts(self.status, self.setup)
        self._record("facts", **found)
        self._json(found)
        return EXIT_SUCCEEDED

    def follow(self, stop: threading.Event | None = None) -> int:
        """Show the feeds and the pending set until *stop* is set or Ctrl-C."""
        stop = stop or threading.Event()
        feeds = self.status.get("feeds")
        feeds = feeds if isinstance(feeds, dict) else {}
        followers = [
            threading.Thread(
                target=self._follow_feed,
                args=(RELAY_NOTIFICATIONS_PATH, _int(feeds.get("notifications")), stop),
                name="probe-notifications",
                daemon=True,
            ),
            threading.Thread(
                target=self._follow_feed,
                args=(RELAY_EVENTS_PATH, _int(feeds.get("events")), stop),
                name="probe-events",
                daemon=True,
            ),
            threading.Thread(
                target=self._follow_pending, args=(stop,), name="probe-pending", daemon=True
            ),
        ]
        self._line(
            f"following thread {self.status.get('codex_thread_id')} "
            f"(writer {self.status.get('writer')}); Ctrl-C ends"
        )
        for follower in followers:
            follower.start()
        try:
            while not stop.wait(0.5):
                pass
        except KeyboardInterrupt:
            stop.set()
        for follower in followers:
            follower.join(timeout=0.1)
        return EXIT_SUCCEEDED

    # --- answers and holds ------------------------------------------------------------------

    def _result(
        self, entry: Mapping[str, Any], decision: str | None, result_text: str | None
    ) -> dict[str, Any] | None:
        """The answer's result: ``{"decision": DECISION}`` or the given JSON, checked against
        the request's method before anything is sent."""
        method = str(entry.get("method"))
        if result_text is not None:
            try:
                result = json.loads(result_text)
            except ValueError as exc:
                self._say_error(f"--result is not JSON ({exc})")
                return None
            if not isinstance(result, dict):
                self._say_error("--result must be a JSON object")
                return None
        elif decision is not None:
            result = {"decision": decision}
        else:
            self._say_error("name a decision, or the whole result with --result JSON")
            return None
        if not entry.get("answerable"):
            self._say_error(f"the relay does not take answers to {method} (not answerable)")
            return None
        problem = check_result(method, result)
        if problem is not None:
            self._say_error(f"{method}: {problem}")
            return None
        return result

    def _send_answer(
        self,
        command: str,
        entry: Mapping[str, Any],
        body: Mapping[str, Any],
        *,
        hold_id: str | None = None,
    ) -> int:
        incarnation = quote(str(entry.get("connection_incarnation")), safe="")
        path = f"{RELAY_SERVER_REQUESTS_PATH}/{incarnation}/{entry.get('sequence')}/{ANSWER}"
        result = body["result"]
        reply = self._call(
            command,
            "POST",
            path,
            body,
            hold_id=hold_id,
            occurrence_id=body["occurrence_id"],
            request_id=body["request_id"],
            rpc_request_id=body["rpc_request_id"],
            method=entry.get("method"),
            decision=decision_of(str(entry.get("method")), result),
            result_digest=canonical_digest(result),
        )
        return self._command_outcome(reply)

    def _save_hold(self, held: Mapping[str, Any]) -> str:
        directory = self.settings.state_dir / HOLDS_DIR
        directory.mkdir(mode=0o700, exist_ok=True)
        _keep_private(directory)
        data = _json_bytes(held)
        for _ in range(8):
            hold_id = secrets.token_hex(4)
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
            try:
                fd = os.open(directory / f"{hold_id}.json", flags, 0o600)
            except FileExistsError:
                continue
            with os.fdopen(fd, "wb") as file:
                file.write(data)
            return hold_id
        raise ProbeError("no free hold id")  # pragma: no cover - 8 collisions of 32 bits

    def _load_hold(self, hold_id: str) -> dict[str, Any]:
        if len(hold_id) != 8 or any(c not in "0123456789abcdef" for c in hold_id):
            raise ProbeError(f"{hold_id!r} is not a hold id (8 hexadecimal characters)")
        path = self.settings.state_dir / HOLDS_DIR / f"{hold_id}.json"
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        except OSError as exc:
            raise ProbeError(f"no hold {hold_id} ({exc.strerror})") from None
        with os.fdopen(fd, "rb") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
                raise ProbeError(f"{path} is not a file of this user")
            raw = file.read(MAX_HOLD_BYTES + 1)
        try:
            held = decode_json_object(raw[:MAX_HOLD_BYTES])
        except ValueError as exc:
            raise ProbeError(f"hold {hold_id} is not readable ({exc})") from None
        body = held.get("body")
        if (
            not isinstance(body, dict)
            or not isinstance(body.get("result"), dict)
            or not all(isinstance(body.get(k), str) for k in ("occurrence_id", "request_id"))
            or not isinstance(body.get("rpc_request_id"), str | int)
            or not all(isinstance(held.get(k), str) for k in ("connection", "incarnation"))
            or not isinstance(held.get("sequence"), int)
        ):
            raise ProbeError(f"hold {hold_id} holds no answer to an occurrence")
        if held.get("relay_epoch") != self.status.get("epoch"):
            self._say_error(
                f"note: hold {hold_id} was made in another life of the relay "
                f"(epoch {held.get('relay_epoch')})"
            )
        return held

    # --- follow -----------------------------------------------------------------------------

    def _follow_feed(self, path: str, after: int, stop: threading.Event) -> None:
        epoch = self.status.get("epoch")
        show = self._show_notification if path == RELAY_NOTIFICATIONS_PATH else self._show_event

        def query() -> dict[str, Any]:
            return {"after": after}

        for page in self._polls(path, query, stop):
            if page.get("epoch") != epoch:
                epoch = page.get("epoch")
                self._line(f"[the relay restarted: epoch {epoch}]")
                after = 0
                continue
            if page.get("gap"):
                self._line(f"[{path}: entries were dropped before these]")
            for entry in page.get("entries") or []:
                if isinstance(entry, dict):
                    show(entry)
                    after = max(after, _int(entry.get("seq")))

    def _follow_pending(self, stop: threading.Event) -> None:
        version: int | None = None
        known: dict[str, dict[str, Any]] = {}

        def query() -> dict[str, Any]:
            return {} if version is None else {"version": version}

        for view in self._polls(RELAY_SERVER_REQUESTS_PATH, query, stop):
            found = view.get("version")
            version = found if isinstance(found, int) else None
            current = {str(e.get("occurrence_id")): e for e in _pending_entries(view)}
            for occurrence, entry in current.items():
                if occurrence not in known:
                    for line in request_lines(entry):
                        self._line(line)
            for occurrence in known:
                if occurrence not in current:
                    self._line(f"[{occurrence} is no longer pending]")
            known = current

    def _polls(
        self, path: str, query: Callable[[], Mapping[str, Any]], stop: threading.Event
    ) -> Iterator[dict[str, Any]]:
        """Long-polls of *path* (``wait_ms`` added to *query*) until *stop*; an unreachable
        relay is said once and tried again each second."""
        failing = False
        while not stop.is_set():
            target = f"{path}?{urlencode({**query(), 'wait_ms': FOLLOW_WAIT_MS})}"
            try:
                reply = self.client.call(
                    "GET", target, timeout_seconds=FOLLOW_WAIT_MS / 1000 + CALL_TIMEOUT_SECONDS
                )
            except ProbeError as exc:
                if not failing:
                    self._line(f"[{exc}; trying again]")
                    failing = True
                stop.wait(RETRY_SECONDS)
                continue
            if failing:
                self._line("[the relay answers again]")
                failing = False
            if reply.status != 200:
                self._line(f"[{path}: {_refusal_text(reply)}]")
                stop.wait(RETRY_SECONDS)
                continue
            if not stop.is_set():
                yield reply.document

    def _show_notification(self, entry: Mapping[str, Any]) -> None:
        method = str(entry.get("method"))
        params = entry.get("params")
        params = params if isinstance(params, dict) else {}
        if method == "item/agentMessage/delta":
            delta = params.get("delta")
            if isinstance(delta, str):
                self._stream(delta)
            return
        item = params.get("item")
        if (
            method == "item/completed"
            and isinstance(item, dict)
            and item.get("type") == "agentMessage"
            and self._end_stream()
        ):
            return  # its text came as deltas
        line = notification_line(method, params)
        if line is not None:
            self._line(line)

    def _show_event(self, entry: Mapping[str, Any]) -> None:
        fields = {k: v for k, v in entry.items() if k not in ("at", "seq", "event")}
        shown = " ".join(f"{k}={json.dumps(v, default=str)}" for k, v in sorted(fields.items()))
        self._line(f"[event {entry.get('event')}{' ' + shown if shown else ''}]")

    # --- output, calls and the log ----------------------------------------------------------

    def _line(self, text: str) -> None:
        with self._print:
            if self._streaming:
                self.out.write("\n")
                self._streaming = False
            self.out.write(text + "\n")
            self.out.flush()

    def _stream(self, text: str) -> None:
        with self._print:
            self.out.write(text)
            self.out.flush()
            self._streaming = True

    def _end_stream(self) -> bool:
        with self._print:
            if not self._streaming:
                return False
            self.out.write("\n")
            self.out.flush()
            self._streaming = False
            return True

    def _json(self, document: Mapping[str, Any]) -> None:
        self._line(json.dumps(document, indent=2, sort_keys=True, default=str))

    def _say_error(self, text: str) -> None:
        print(f"orbital-codex probe: {text}", file=self.errors, flush=True)

    def _pending_view(self) -> dict[str, Any]:
        reply = self.client.call("GET", RELAY_SERVER_REQUESTS_PATH)
        if reply.status != 200:
            raise ProbeError(f"the pending set: {_refusal_text(reply)}")
        return reply.document

    def _turn_in_progress(self) -> tuple[str | None, str | None]:
        """The turn in progress on the thread, from ``thread/read`` with its turns (``None`` if
        none is); and, if the relay or the app-server refused that read, why the turn is
        unknown (Codex 0.172.0 refuses the turns of a thread its app-server started, as a probe
        relay's scratch thread is until the relay restarts)."""
        reply = self.client.call(
            "POST", RELAY_RPC_PATH, {"method": "thread/read", "params": {"includeTurns": True}}
        )
        if reply.status != 200:
            return None, _refusal_text(reply)
        rpc_error = reply.document.get("rpc_error")
        if isinstance(rpc_error, dict):
            return None, _rpc_error_text(rpc_error)
        result = reply.document.get("result")
        thread = result.get("thread") if isinstance(result, dict) else None
        turns = thread.get("turns") if isinstance(thread, dict) else None
        for turn in reversed(turns if isinstance(turns, list) else []):
            if isinstance(turn, dict) and turn.get("status") == "inProgress":
                found = turn.get("id")
                return (found if isinstance(found, str) else None), None
        return None, None

    def _call(
        self,
        command: str,
        http_method: str,
        path: str,
        document: Mapping[str, Any] | None,
        **fields: Any,
    ) -> Reply:
        """One exchange, recorded in the probe log with what it got (or that it failed)."""
        record: dict[str, Any] = {"command": command, "http_method": http_method, "path": path}
        record.update(fields)
        try:
            reply = self.client.call(http_method, path, document)
        except ProbeError as exc:
            self._record("call", **record, error=str(exc))
            raise
        record.update(status=reply.status, code=_error_code(reply.document))
        record.update({k: v for k, v in outcome_fields(reply.document).items() if v is not None})
        self._record("call", **record)
        return reply

    def _command_outcome(self, reply: Reply, *, applied_only: bool = True) -> int:
        """Show a command's outcome; ``0`` when it applied (or, for a query, was found)."""
        if self.as_json:
            self._json(reply.document)
        elif reply.status != 200:
            self._say_error(_refusal_text(reply))
        else:
            for line in command_lines(reply.document.get("command")):
                self._line(line)
        command = reply.document.get("command")
        state = command.get("state") if isinstance(command, dict) else None
        if reply.status != 200:
            return EXIT_FAILED
        return EXIT_SUCCEEDED if state == "applied" or not applied_only else EXIT_FAILED

    def _record(self, record: str, **fields: Any) -> None:
        log = self._open_log()
        if log is not None:
            log.write(record, {k: v for k, v in fields.items() if v is not None})

    def _open_log(self) -> ProbeLog | None:
        if not self._log_tried:
            self._log_tried = True
            log = ProbeLog(probe_log_path(self.settings.state_dir), "probe")
            try:
                log.open()
            except OSError as exc:
                self._say_error(f"warning: the probe log cannot be written ({exc})")
            else:
                self._log = log
        return self._log

    def close(self) -> None:
        if self._log is not None:
            self._log.close()
            self._log = None


# --- what is shown and logged ------------------------------------------------------------------


def answer_body(
    entry: Mapping[str, Any], result: Mapping[str, Any], request_id: str, version: object
) -> dict[str, Any]:
    """An answer bound to the occurrence *entry* (R3 7.2), as the guard takes it."""
    return {
        "request_id": request_id,
        "occurrence_id": entry.get("occurrence_id"),
        "rpc_request_id": entry.get("request_id"),
        "codex_thread_id": entry.get("codex_thread_id"),
        "turn_id": entry.get("turn_id"),
        "item_id": entry.get("item_id"),
        "params_digest": entry.get("params_digest"),
        "result": dict(result),
        "controller": CONTROLLER,
        "pending_version": version if isinstance(version, int) else None,
    }


def outcome_fields(document: Mapping[str, Any]) -> dict[str, Any]:
    """A command's outcome as the probe log keeps it: ids, its state and reason, the turn it
    started, an app-server's refusal code; never its result's text."""
    command = document.get("command")
    if not isinstance(command, dict):
        return {}
    result = command.get("result")
    result = result if isinstance(result, dict) else {}
    code = result.get("rpc_error_code")
    return {
        # The relay's own record of what it did: "answer", or a method such as "turn/start"
        "action": logged_id(command.get("action")),
        "state": logged_word(command.get("state")),
        "reason": logged_word(command.get("reason")),
        "turn_id": logged_id(result.get("turn_id")),
        "rpc_error_code": code if isinstance(code, int) else None,
    }


def turns_summary(turns: object) -> list[dict[str, Any]]:
    """Turns as the probe log keeps them: each turn's and item's id, type and status, and a
    user message's client id (its ``say``'s request id, R3 7.2), never text."""
    summary = []
    for turn in turns if isinstance(turns, list) else []:
        if not isinstance(turn, dict):
            continue
        items = []
        for item in turn.get("items") or []:
            if not isinstance(item, dict):
                continue
            fields = {
                "id": logged_id(item.get("id")),
                "type": logged_word(item.get("type")),
                "status": logged_word(item.get("status")),
                "client_id": logged_id(item.get("clientId")),
            }
            items.append({k: v for k, v in fields.items() if v is not None})
        summary.append(
            {
                "id": logged_id(turn.get("id")),
                "status": logged_word(turn.get("status")),
                "items": items,
            }
        )
    return summary


def turns_lines(turns: object) -> list[str]:
    """Turns as the screen shows them, text included."""
    lines = []
    for turn in turns if isinstance(turns, list) else []:
        if not isinstance(turn, dict):
            continue
        lines.append(f"turn {turn.get('id')}: {turn.get('status')}")
        for item in turn.get("items") or []:
            if isinstance(item, dict):
                status = f" {item['status']}" if isinstance(item.get("status"), str) else ""
                text = item_text(item)
                shown = f": {_short(text)}" if text else ""
                lines.append(f"  {item.get('type')} {item.get('id')}{status}{shown}")
    return lines or ["no turns"]


def item_text(item: Mapping[str, Any]) -> str:
    """What an item says, for the screen: a message's text, a command."""
    kind = item.get("type")
    if kind == "userMessage":
        content = item.get("content")
        parts = [
            str(part.get("text"))
            for part in (content if isinstance(content, list) else [])
            if isinstance(part, dict) and part.get("type") == "text"
        ]
        return " ".join(parts)
    if kind == "commandExecution":
        command = item.get("command")
        return f"$ {command}" if isinstance(command, str) else ""
    text = item.get("text")
    return text if isinstance(text, str) else ""


def notification_line(method: str, params: Mapping[str, Any]) -> str | None:
    """A notification as one screen line, or ``None`` for one not shown."""
    turn = params.get("turn")
    turn = turn if isinstance(turn, dict) else {}
    item = params.get("item")
    item = item if isinstance(item, dict) else {}
    kind = item.get("type")
    if method == "turn/started":
        return f"-- turn {turn.get('id')} started"
    if method == "turn/completed":
        return f"-- turn {turn.get('id')} {turn.get('status')}"
    if method == "item/started":
        if kind == "userMessage":
            return f"> {item_text(item)}"
        if kind == "commandExecution":
            return item_text(item)
        if kind in ("agentMessage", "reasoning"):
            return None
        return f"[{kind} {item.get('id')} started]"
    if method == "item/completed":
        if kind in ("userMessage", "reasoning"):
            return None
        if kind == "agentMessage":
            return str(item.get("text", ""))
        if kind == "commandExecution":
            return f"[command {item.get('status')}, exit code {item.get('exitCode')}]"
        return f"[{kind} {item.get('status') or 'completed'}]"
    if method == "serverRequest/resolved":
        return f"[server request {params.get('requestId')!r} resolved]"
    if method == "thread/status/changed":
        status = params.get("status")
        if isinstance(status, dict):
            flags = status.get("activeFlags") or []
            suffix = f" ({', '.join(map(str, flags))})" if flags else ""
            return f"[thread {status.get('type')}{suffix}]"
        return f"[thread {status}]"
    if method == "error":
        error = params.get("error")
        message = error.get("message") if isinstance(error, dict) else None
        return f"[error: {message}]"
    if method.startswith(QUIET_PREFIXES):
        return None
    return f"[{method}]"


def request_lines(entry: Mapping[str, Any]) -> list[str]:
    """A pending request for the screen: its occurrence, method, connection and what it asks."""
    occurrence = entry.get("occurrence_id")
    state = "answerable" if entry.get("answerable") else "not answerable here"
    lines = [
        f"REQUEST {occurrence} {entry.get('method')} on the {entry.get('connection')} "
        f"connection, id {entry.get('request_id')!r} ({state})",
        f"  asks: {asks(entry.get('params'))}",
    ]
    if entry.get("answered_elsewhere_by"):
        lines.append(f"  answered through its twin {entry.get('answered_elsewhere_by')}")
    if entry.get("answerable"):
        lines.append(f"  answer: orbital-codex probe answer {occurrence} accept|decline")
    for twin in entry.get("twins") or []:
        if isinstance(twin, dict):
            lines.append(
                f"  twin {twin.get('occurrence_id')} on the {twin.get('connection')} connection"
            )
    return lines


def asks(params: object) -> str:
    """What a server request asks, for the screen."""
    if not isinstance(params, dict):
        return "(nothing)"
    parts = []
    command = params.get("command")
    if isinstance(command, list):
        command = " ".join(str(part) for part in command)
    if isinstance(command, str):
        parts.append(f"$ {command}")
    for name in ("cwd", "reason", "grantRoot", "message"):
        value = params.get(name)
        if isinstance(value, str):
            parts.append(f"{name}: {value}")
    changes = params.get("fileChanges", params.get("changes"))
    if isinstance(changes, dict | list):
        parts.append(f"{len(changes)} file change(s)")
    questions = params.get("questions")
    if isinstance(questions, list):
        texts = [str(q.get("question")) for q in questions if isinstance(q, dict)]
        parts.append(f"questions: {' | '.join(texts)}")
    return "; ".join(parts) or "(no details)"


def command_lines(command: object) -> list[str]:
    """A command's outcome for the screen."""
    if not isinstance(command, dict):
        return ["no command in the answer"]
    result = command.get("result")
    extra = f" {json.dumps(result, sort_keys=True)}" if result else ""
    reason = f" ({command.get('reason')})" if command.get("reason") else ""
    return [
        f"{command.get('action')} {command.get('request_id')}: {command.get('state')}"
        f"{reason}{extra}"
    ]


# --- facts (R3 12.5) --------------------------------------------------------------------------


def gather_facts(status: Mapping[str, Any], setup: Mapping[str, Any]) -> dict[str, Any]:
    """What K10's and OD-9's verdicts are read against. Nothing secret is read: no process's
    environment or memory, no token, no key."""
    relay_pid = setup.get("relay_pid")
    codex_bin = setup.get("codex_bin")
    found_bin = shutil.which(codex_bin) if isinstance(codex_bin, str) else None
    paths = {
        "release_dir": setup.get("release_dir"),
        "state_dir": setup.get("state_dir"),
        "store": setup.get("store"),
        "attach_socket": setup.get("attach_socket"),
        "tui_socket": setup.get("tui_socket"),
        "probe_log": setup.get("log"),
        "codex_bin": found_bin,
    }
    return {
        "probe_process": {
            "pid": os.getpid(),
            "uid": os.getuid(),
            "euid": os.geteuid(),
            "gid": os.getgid(),
            "groups": sorted(os.getgroups()),
            "user": _user_name(os.geteuid()),
        },
        "relay_process": process_facts(relay_pid) if isinstance(relay_pid, int) else None,
        "sysctls": {name: sysctl(name) for name in SYSCTLS},
        "paths": {
            label: path_facts(path) if isinstance(path, str) else None
            for label, path in paths.items()
        },
        "codex_bin_named": codex_bin,
        "app_server_url": setup.get("app_server_url"),
        "policy": setup.get("policy"),
        "versions": {"release": setup.get("release"), "codex": setup.get("codex_version")},
        "relay_writer": status.get("writer"),
        "tui": status.get("tui"),
    }


def process_facts(pid: int) -> dict[str, Any]:
    """A process's user, its parent (the supervisor, if any) and whether its ``/proc`` files
    are root's (a non-dumpable process, D18); its executable where ``/proc`` shows it."""
    facts: dict[str, Any] = {"pid": pid}
    fields = _proc_status(pid)
    if fields is None:
        facts["running"] = False
        return facts
    facts["running"] = True
    facts["uid"] = _first_int(fields.get("Uid"))
    facts["user"] = _user_name(facts["uid"]) if facts["uid"] is not None else None
    parent = _first_int(fields.get("PPid"))
    facts["parent_pid"] = parent
    facts["parent_name"] = _comm(parent) if parent else None
    try:
        facts["proc_files_uid"] = Path(f"/proc/{pid}/environ").stat().st_uid
    except OSError as exc:
        facts["proc_files_uid"] = None
        facts["proc_files_error"] = exc.strerror
    try:
        facts["exe"] = str(Path(f"/proc/{pid}/exe").readlink())
    except OSError as exc:
        facts["exe"] = None
        facts["exe_error"] = exc.strerror
    return facts


def path_facts(path: str) -> dict[str, Any]:
    """A path's kind, owner and mode (the path itself, a link not followed), its directory's
    owner and mode, and whether this user may write each."""
    facts: dict[str, Any] = {"path": path}
    where = Path(path)
    try:
        info = where.lstat()
    except OSError as exc:
        facts["exists"] = False
        facts["error"] = exc.strerror
        return facts
    facts.update(_owner_mode(info))
    facts["kind"] = _kind(info.st_mode)
    facts["writable_by_this_user"] = os.access(where, os.W_OK, follow_symlinks=False)
    if stat.S_ISLNK(info.st_mode):
        try:
            facts["target"] = str(where.readlink())
        except OSError as exc:  # replaced since the lstat
            facts["target"] = None
            facts["target_error"] = exc.strerror
        # realpath, not Path.resolve: before 3.13 that raises RuntimeError on a link loop.
        facts["resolved"] = os.path.realpath(where)
    parent = where.absolute().parent
    try:
        facts["directory"] = {
            "path": str(parent),
            **_owner_mode(parent.stat()),
            "writable_by_this_user": os.access(parent, os.W_OK),
        }
    except OSError as exc:
        facts["directory"] = {"path": str(parent), "error": exc.strerror}
    return facts


def sysctl(name: str) -> str | None:
    """A sysctl's value as ``/proc/sys`` shows it, or ``None`` where it does not exist."""
    try:
        return Path("/proc/sys", *name.split(".")).read_text(encoding="ascii").strip()
    except OSError:
        return None


def _owner_mode(info: os.stat_result) -> dict[str, Any]:
    return {
        "uid": info.st_uid,
        "owner": _user_name(info.st_uid),
        "gid": info.st_gid,
        "mode": f"{stat.S_IMODE(info.st_mode):04o}",
    }


def _kind(mode: int) -> str:
    for test, kind in (
        (stat.S_ISLNK, "link"),
        (stat.S_ISDIR, "directory"),
        (stat.S_ISREG, "file"),
        (stat.S_ISSOCK, "socket"),
    ):
        if test(mode):
            return kind
    return "other"


def _proc_status(pid: int) -> dict[str, str] | None:
    try:
        text = Path(f"/proc/{pid}/status").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    fields = {}
    for line in text.splitlines():
        name, _, value = line.partition(":")
        fields[name.strip()] = value.strip()
    return fields


def _comm(pid: int) -> str | None:
    with contextlib.suppress(OSError):
        return Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="replace").strip()
    return None


def _first_int(value: str | None) -> int | None:
    parts = [] if value is None else value.split()
    with contextlib.suppress(ValueError):
        return int(parts[0]) if parts else None
    return None


def _user_name(uid: int) -> str | None:
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return None


# --- helpers ------------------------------------------------------------------------------------


def _json_bytes(document: Mapping[str, Any]) -> bytes:
    """Compact UTF-8 JSON (signed as sent, byte for byte)."""
    return json.dumps(document, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def _keep_private(directory: Path) -> None:
    """Check that *directory* is a directory of this user, not a link, and give it mode
    ``0700`` if it has another (one made by hand, say)."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open(directory, flags)
    except OSError as exc:
        raise ProbeError(f"{directory} is not a directory of this user ({exc.strerror})") from None
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid():
            raise ProbeError(f"{directory} is not a directory of this user")
        if stat.S_IMODE(info.st_mode) != 0o700:
            os.fchmod(fd, 0o700)
    finally:
        os.close(fd)


def _request_id(given: str | None) -> str:
    if given is None:
        return str(uuid.uuid4())
    if not is_uuid(given):
        raise ProbeError(f"{given!r} is not a canonical UUID")
    return given


def _error_code(document: Mapping[str, Any]) -> str | None:
    error = document.get("error")
    code = error.get("code") if isinstance(error, dict) else None
    return code if isinstance(code, str) else None


def _refusal_text(reply: Reply) -> str:
    error = reply.document.get("error")
    message = error.get("message") if isinstance(error, dict) else None
    return f"refused {reply.status} {_error_code(reply.document)}: {message}"


def _rpc_error_text(rpc_error: Mapping[str, Any]) -> str:
    """The app-server's refusal as the relay passed it on: its words, which name the method,
    and its JSON-RPC code."""
    return f"{rpc_error.get('message')} (JSON-RPC {rpc_error.get('code')})"


def _pending_entries(view: Mapping[str, Any]) -> Iterator[dict[str, Any]]:
    for entry in view.get("requests") or []:
        if isinstance(entry, dict):
            yield entry


def _find(view: Mapping[str, Any], occurrence_id: str) -> dict[str, Any] | None:
    """The pending occurrence *occurrence_id*, a twin included."""
    for entry in _pending_entries(view):
        if entry.get("occurrence_id") == occurrence_id:
            return entry
        for twin in entry.get("twins") or []:
            if isinstance(twin, dict) and twin.get("occurrence_id") == occurrence_id:
                return twin
    return None


def _same_path(found: str, expected: Path) -> bool:
    return os.path.realpath(found) == os.path.realpath(expected)


def _short(text: str, limit: int = 100) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def _int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


# --- the command line ---------------------------------------------------------------------------


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """``orbital-codex probe``'s options and commands."""
    parser.add_argument("--json", action="store_true", help="print the relay's answers as JSON")
    commands = parser.add_subparsers(dest="probe_command", metavar="COMMAND", required=True)
    commands.add_parser("status", help="the relay's status")
    commands.add_parser("follow", help="notifications, events and server requests as they come")
    say = commands.add_parser("say", help="start a turn with TEXT")
    say.add_argument("text", metavar="TEXT")
    say.add_argument("--request-id", help="the command's request id (default: a new UUID)")
    commands.add_parser("pending", help="the pending server requests")
    for name, text in (
        ("answer", "answer a pending server request"),
        ("hold", "build an answer and keep it unsent"),
    ):
        sub = commands.add_parser(name, help=text)
        sub.add_argument("occurrence", metavar="OCCURRENCE", help="INCARNATION/SEQUENCE")
        sub.add_argument("decision", metavar="DECISION", nargs="?", help="accept, decline, …")
        sub.add_argument("--result", metavar="JSON", help="the whole result instead")
        if name == "answer":
            sub.add_argument("--request-id", help="the command's request id (default: new)")
    for name, text in (
        ("release", "send a held answer through the relay"),
        ("raw", "send a held answer's result around the guard"),
    ):
        commands.add_parser(name, help=text).add_argument("hold", metavar="HOLD")
    interrupt = commands.add_parser("interrupt", help="interrupt a turn")
    interrupt.add_argument("--turn", help="the turn (default: the one in progress)")
    interrupt.add_argument("--request-id", help="the command's request id (default: new)")
    commands.add_parser("read", help="thread/read with its turns")
    commands.add_parser("handoff", help="hand the writer over").add_argument(
        "writer", choices=WRITERS
    )
    commands.add_parser("command", help="a command's recorded outcome").add_argument(
        "request_id", metavar="REQUEST_ID"
    )
    commands.add_parser("facts", help="facts for K10's and OD-9's verdicts")


def probe_command(
    args: argparse.Namespace,
    environment: MutableMapping[str, str] | None = None,
    *,
    out: TextIO | None = None,
    errors: TextIO | None = None,
) -> int:
    """Run one probe command; its exit status."""
    out = sys.stdout if out is None else out
    errors = sys.stderr if errors is None else errors
    try:
        settings = ProbeSettings.from_env(os.environ if environment is None else environment)
    except ValueError as exc:
        print(f"orbital-codex probe: error: {exc}", file=errors)
        return EXIT_USAGE
    client = RelayClient(settings.host, settings.port, settings.key)
    probe = Probe(settings, client, out=out, errors=errors, as_json=args.json)
    try:
        probe.check()
        return _dispatch(probe, args)
    except ProbeError as exc:
        print(f"orbital-codex probe: error: {exc}", file=errors)
        return EXIT_FAILED
    finally:
        probe.close()


def _dispatch(probe: Probe, args: argparse.Namespace) -> int:
    command = args.probe_command
    if command == "status":
        return probe.status_command()
    if command == "follow":
        return probe.follow()
    if command == "say":
        return probe.say(args.text, args.request_id)
    if command == "pending":
        return probe.pending()
    if command == "answer":
        return probe.answer(args.occurrence, args.decision, args.result, args.request_id)
    if command == "hold":
        return probe.hold(args.occurrence, args.decision, args.result)
    if command == "release":
        return probe.release(args.hold)
    if command == "raw":
        return probe.raw(args.hold)
    if command == "interrupt":
        return probe.interrupt(args.turn, args.request_id)
    if command == "read":
        return probe.read()
    if command == "handoff":
        return probe.handoff(args.writer)
    if command == "command":
        return probe.command(args.request_id)
    return probe.facts()
