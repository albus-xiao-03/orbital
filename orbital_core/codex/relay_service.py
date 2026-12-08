"""The relay service, ``orbital-codex serve`` (plan R1a 5.2, 5.7, 8.6; D8, D18).

At start: its state directory (``0700``), its lock (a second relay on the same state refuses
to start, D8), non-dumpable (D18), its store bound to thread C, a fresh epoch; then Codex's
app-server under a fresh capability token, the relay's own connection resumed on thread C,
the TUI proxy and attach socket, and the ``/r1/`` listener under the relay key. An upkeep
loop restarts the app-server if it exits and reconnects the relay's connection if it drops,
each reconnection a new incarnation.
"""

from __future__ import annotations

import logging
import os
import secrets
import threading
import time
import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from orbital_core.bridges.auth.message_authenticator import MessageAuthenticator
from orbital_core.bridges.auth.nonce_cache import NonceCache
from orbital_core.bridges.models.attestation import Attestation
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.utils import format_time, is_uuid, utc_now
from orbital_core.bridges.utils import ExclusiveLock, boot_clock_ns, make_non_dumpable
from orbital_core.codex.app_server_link import AppServerLink, AppServerLinkError
from orbital_core.codex.app_server_process import AppServerError, AppServerProcess, codex_version
from orbital_core.codex.attestation_ledger import AttestationLedger, LedgerError
from orbital_core.codex.relay_config import RelayConfig
from orbital_core.codex.relay_request_handler import RelayRefusalError
from orbital_core.codex.relay_server import RelayServer
from orbital_core.codex.relay_store import LedgerEntry, RelayStore
from orbital_core.codex.tui_proxy import AttachServer, ProxyError, ThreadLock, TuiProxy
from orbital_core.codex.utils import RELAY_SERVICE, RELEASE

LOG = logging.getLogger(__name__)

RECONNECT_BACKOFF_SECONDS = (1.0, 2.0, 5.0, 10.0)


class RelayStartError(Exception):
    """The relay cannot start (its state, the app-server or thread C)."""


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
        self._store: RelayStore | None = None
        self._ledger: AttestationLedger | None = None
        self._app_server = AppServerProcess(
            config.codex_bin, log_path=config.app_server_log_path, environment=environment
        )
        self._link = AppServerLink(
            config.codex_thread_id, self._on_notification, on_closed=self._on_link_closed
        )
        self.thread_lock = ThreadLock(config.codex_thread_id)
        self._proxy = TuiProxy(
            config.proxy_dir,
            self.thread_lock,
            self._upstream,
            grant_seconds=config.attach_token_seconds,
        )
        self._attach = AttachServer(config.attach_socket_path, self._proxy)
        self._server: RelayServer | None = None
        self._threads: list[threading.Thread] = []
        self._stopping = threading.Event()
        self.epoch = secrets.token_hex(16)
        self.started_at: datetime | None = None
        self._codex_version: str | None = None
        self._lease: dict[str, Any] | None = None
        self._reconnects = 0
        self._next_attempt = 0.0
        self._incarnation: str | None = None

    # --- life cycle ------------------------------------------------------------------------

    @property
    def port(self) -> int:
        if self._server is None:
            raise RuntimeError("the relay is not serving")
        return self._server.port

    @property
    def ledger(self) -> AttestationLedger:
        if self._ledger is None:
            raise RuntimeError("the relay is not started")
        return self._ledger

    def start(self) -> None:
        """Start everything in order; raises on the first failure, leaving nothing running."""
        try:
            self._start()
        except BaseException:
            self._close()
            raise

    def _start(self) -> None:
        state = self.config.state_dir
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        if state.stat().st_uid != os.geteuid():
            raise RelayStartError(f"{state} belongs to another user")
        state.chmod(0o700)
        self._lock.acquire()
        if not make_non_dumpable():
            self.log.warning("the relay could not make itself non-dumpable (D18)")
        self._store = RelayStore.open(
            self.config.store_path, release=RELEASE, codex_thread_id=self.config.codex_thread_id
        )
        self._ledger = AttestationLedger(self._store, self.config.codex_thread_id)
        self.started_at = utc_now()
        self._codex_version = codex_version(self.config.codex_bin, self._environment)
        try:
            self._app_server.start(self.config.app_server_start_seconds)
        except AppServerError as exc:
            raise RelayStartError(str(exc)) from None
        try:
            self._connect()
        except AppServerLinkError as exc:
            raise RelayStartError(
                f"thread {self.config.codex_thread_id} cannot be resumed ({exc})"
            ) from None
        self._proxy.prepare()
        self._attach.start()
        self._server = RelayServer(
            (self.config.bind, self.config.port),
            self,
            log=self.log,
            max_request_bytes=self.config.max_request_bytes,
            socket_timeout_seconds=self.config.socket_timeout_seconds,
            authenticator=MessageAuthenticator(
                self.config.key,
                clock_skew_seconds=self.config.clock_skew_seconds,
                nonce_cache=NonceCache(ttl_seconds=2 * self.config.clock_skew_seconds),
            ),
        )
        serve = threading.Thread(target=self._server.serve_forever, name="relay-r1", daemon=True)
        upkeep = threading.Thread(target=self._upkeep_loop, name="relay-upkeep", daemon=True)
        self._threads = [serve, upkeep]
        for thread in self._threads:
            thread.start()
        self.log.info(
            "relay serving /r1/ on %s:%s for thread %s (epoch %s)",
            self.config.bind,
            self._server.port,
            self.config.codex_thread_id,
            self.epoch,
        )

    def serve_forever(self) -> None:
        """Block until :meth:`stop`."""
        self._stopping.wait()

    def stop(self) -> None:
        """Stop serving and release everything (idempotent)."""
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
        if self._server is not None:
            self._server.server_close()
            self._server = None
        self._attach.close()
        self._proxy.close()
        self._link.close()
        self._app_server.stop()
        if self._store is not None:
            if self._incarnation is not None:
                self._end_incarnation(self._incarnation)
            self._store.close()
            self._store = None
        self._lock.release()

    # --- app-server ------------------------------------------------------------------------

    def _connect(self) -> None:
        store = self._require_store()
        incarnation = str(uuid.uuid4())
        with store.transaction():
            store.begin_incarnation(incarnation, self.epoch, self._app_server.pid, utc_now())
        self._incarnation = incarnation
        try:
            self._link.open(self._app_server.url, self._app_server.token, incarnation=incarnation)
        except (AppServerLinkError, AppServerError):
            self._end_incarnation(incarnation)
            raise

    def _end_incarnation(self, incarnation: str) -> None:
        store = self._store
        if store is None:
            return
        try:
            with store.transaction():
                store.end_incarnation(incarnation, utc_now())
        except Exception:  # pragma: no cover - the store failed; the next start records it
            self.log.exception("the end of connection %s was not recorded", incarnation)

    def _on_link_closed(self, incarnation: str) -> None:
        self._end_incarnation(incarnation)
        if not self._stopping.is_set():
            self.log.warning("the relay's app-server connection %s closed", incarnation)

    def _on_notification(self, incarnation: str, method: str, params: Mapping[str, Any]) -> None:
        self.thread_lock.learn({"params": params})
        ledger = self._ledger
        if ledger is not None:
            ledger.observe(incarnation, method, params)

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
        """Expire attestations; restart the app-server or reconnect when needed."""
        if self._ledger is not None:
            self._ledger.entries(limit=1)
        if self._link.connected and self._app_server.running:
            self._reconnects = 0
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
                self._link.close()
                self._app_server.start(self.config.app_server_start_seconds)
            self._connect()
        except (AppServerError, AppServerLinkError) as exc:
            self.log.warning(
                "the relay cannot reach thread %s yet: %s", self.config.codex_thread_id, exc
            )
            return
        self.log.info("the relay's connection to thread %s is back", self.config.codex_thread_id)

    # --- /r1/ ------------------------------------------------------------------------------

    def hello_document(self) -> dict[str, Any]:
        store = self._require_store()
        return {
            "boot_ns": boot_clock_ns(),
            "service": RELAY_SERVICE,
            "instance_id": store.instance_id,
            "epoch": self.epoch,
            "started_at": format_time(self.started_at or utc_now()),
            "codex_thread_id": self.config.codex_thread_id,
            "versions": {"relay": RELEASE, "codex": self._codex_version},
            "app_server": {
                "running": self._app_server.running,
                "connected": self._link.connected,
                "connection_incarnation": self._link.incarnation,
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

    def _require_store(self) -> RelayStore:
        if self._store is None:
            raise RuntimeError("the relay is not started")
        return self._store
