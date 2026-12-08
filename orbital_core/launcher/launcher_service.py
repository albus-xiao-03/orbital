"""The launcher service, ``orbital-launcher serve`` in the launch sandbox (plan R1a 5.7, 6.4, 7.4,
8.2, 8.6; D8, D18, D29, D32).

At start: placement (no protected path under the project root), its state directory (``0700``,
its own), its lock (a second launcher on the same state refuses to start, D8), non-dumpable
(D18), its record, a fresh epoch; then the facts it reports: the pinned Claude Code's version,
Landlock's ABI, the managed settings' digests and the qualification records that apply to them
(D32); then ``/l1/`` under the launcher key.

It keeps a time bound of the host's clock from the clock stamp on every lease and command
(D29), using only exchanges made with this incarnation. Commands are idempotent by id: a copy
is answered from its record and acts on nothing; a command for an earlier epoch of the
launcher is ``not_applied: epoch_superseded``.

``open_dispatch`` records one task's permission. For an activation it first checks your signed
bytes itself, before anything acts on them: the must-understand rules, the signature against
its own copy of your trusted signers, the host's current authorization epoch, and the binding
of the dispatch to what you signed (section 6.4). It refuses a mode without a qualification
record that applies, except under the test profile (D32), and a dispatch without a time bound
or past its deadline. ``close_dispatch`` closes one. The process owner, the session gates and
the transition commands are not part of this service yet: ``start``, ``freeze``,
``terminate``, ``set_deadline``, ``abort_transition``, ``drain_session`` and ``revoke_drain``
are refused ``not_implemented`` and act on nothing.

``GET /l1/context`` describes what a session would load and its history head. A transcript
ORBITAL did not produce is pinned the first time it is described: that query is its
enrollment, and every later description returns the pinned head (section 6.4).
"""

from __future__ import annotations

import hashlib
import logging
import os
import secrets
import stat
import threading
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from orbital_core.bridges.auth.message_authenticator import MessageAuthenticator
from orbital_core.bridges.auth.nonce_cache import NonceCache
from orbital_core.bridges.models.decision_context import MANAGED_HOOKS, HistoryHead, HistoryKind
from orbital_core.bridges.models.decision_verdict import DecisionVerdict
from orbital_core.bridges.models.dispatch_grant import DispatchGrant, LaunchMode
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.launcher_command import (
    CommandReceipt,
    HostClockStamp,
    LauncherCommand,
    LauncherCommandKind,
    ReceiptState,
)
from orbital_core.bridges.models.operator_decision import OperatorDecision
from orbital_core.bridges.models.time_bound import TimeBound, from_unix_ns, to_unix_ns
from orbital_core.bridges.models.utils import (
    canonical_json,
    format_time,
    is_epoch,
    is_uuid,
    utc_now,
)
from orbital_core.bridges.utils import (
    TOOL_ENVIRONMENT,
    ExclusiveLock,
    boot_clock_ns,
    decode_base64,
    make_non_dumpable,
)
from orbital_core.launcher.control_server import ControlServer, LauncherRefusalError
from orbital_core.launcher.launcher_config import LauncherConfig, PlacementError
from orbital_core.launcher.launcher_store import LauncherStore, ObjectRow
from orbital_core.launcher.utils import (
    LAUNCHER_SERVICE,
    MAX_DECISION_BYTES,
    RELEASE,
    CheckedDecision,
    DecisionCheckError,
    ManagedSettings,
    QualificationError,
    QualificationRecord,
    check_signed_decision,
    claude_version,
    landlock_abi,
    load_qualification,
    read_managed_settings,
    release_copy_dir,
    transcript_head,
    transcript_path,
)

LOG = logging.getLogger(__name__)

KIND_DISPATCH = "dispatch"
KIND_TRANSITION = "transition"
KIND_EXTENSION = "extension"
KIND_SESSION = "session"
NOT_RECEIVED = "not_received"
MAX_DISPATCH_RECORDS = 500
HASH_CHUNK = 1024 * 1024

_Effect = Callable[[], None]


class LauncherStartError(Exception):
    """The launcher cannot start (placement, state, or its listener)."""


class _EpochSupersededError(Exception):
    """Signed bytes of an authorization epoch other than the host's current one."""


class LauncherService:
    """One launcher for one launch sandbox (D8)."""

    def __init__(
        self,
        config: LauncherConfig,
        *,
        log: logging.Logger | None = None,
        boot_clock: Callable[[], int] = boot_clock_ns,
    ) -> None:
        self.config = config
        self.log = log or LOG
        self._boot_clock = boot_clock
        self._lock = ExclusiveLock(config.lock_path, "launcher")
        self._store: LauncherStore | None = None
        self._server: ControlServer | None = None
        self._threads: list[threading.Thread] = []
        self._stopping = threading.Event()
        self._guard = threading.RLock()
        self._time = TimeBound(drift_ppm=config.drift_ppm)
        self.epoch = secrets.token_hex(16)
        self.started_at: datetime | None = None
        self._started_boot_ns = 0
        self._claude_code: str | None = None
        self._landlock_abi: int | None = None
        self._lease: dict[str, Any] | None = None

    # --- life cycle ------------------------------------------------------------------------

    @property
    def port(self) -> int:
        if self._server is None:
            raise RuntimeError("the launcher is not serving")
        return self._server.port

    @property
    def store(self) -> LauncherStore:
        return self._require_store()

    @property
    def time_bound(self) -> TimeBound:
        return self._time

    def start(self) -> None:
        """Start everything in order; raises on the first failure, leaving nothing running."""
        try:
            self._start()
        except BaseException:
            self._close()
            raise

    def _start(self) -> None:
        config = self.config
        try:
            config.check_placement()
        except PlacementError as exc:
            raise LauncherStartError(str(exc)) from None
        state = config.state_dir
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        if state.stat().st_uid != os.geteuid():
            raise LauncherStartError(f"{state} belongs to another user")
        state.chmod(0o700)
        self._lock.acquire()
        if not make_non_dumpable():
            self.log.warning("the launcher could not make itself non-dumpable (D18)")
        config.runtime_dir.mkdir(mode=0o700, exist_ok=True)
        self._store = LauncherStore.open(config.store_path, release=RELEASE)
        self.started_at = utc_now()
        self._started_boot_ns = self._boot_clock()
        self._claude_code = claude_version(config.claude_bin, self._probe_environment())
        if self._claude_code is None:
            self.log.warning("the pinned Claude Code at %s reports no version", config.claude_bin)
        self._landlock_abi = landlock_abi()
        settings, settings_error = self._settings()
        records, qualification_error = self._qualification(settings)
        self._append(
            "launcher_started",
            detail={
                "claude_code": self._claude_code,
                "landlock_abi": self._landlock_abi,
                "managed_settings_sha256": None if settings is None else settings.sha256,
                "managed_settings_error": settings_error,
                "qualified_modes": sorted({r.mode.value for r in records if r.qualified}),
                "qualification_error": qualification_error,
                "test_profile": config.test_profile,
            },
        )
        self._server = ControlServer(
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
        serve = threading.Thread(target=self._server.serve_forever, name="launcher-l1", daemon=True)
        self._threads = [serve]
        serve.start()
        self.log.info(
            "launcher serving /l1/ on %s:%s for %s (epoch %s%s)",
            config.bind,
            self._server.port,
            config.project_root,
            self.epoch,
            ", test profile" if config.test_profile else "",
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
        if self._store is not None:
            self._store.close()
            self._store = None
        self._lock.release()

    # --- facts -----------------------------------------------------------------------------

    def _probe_environment(self) -> dict[str, str]:
        """An explicit environment for ``claude --version`` (D18): no ORBITAL variable, no
        credential, updates disabled, its home the launcher's runtime directory."""
        return {
            **TOOL_ENVIRONMENT,
            "HOME": str(self.config.runtime_dir),
            "DISABLE_AUTOUPDATER": "1",
            "DISABLE_UPDATES": "1",
        }

    def _settings(self) -> tuple[ManagedSettings | None, str | None]:
        try:
            return read_managed_settings(self.config.managed_settings_path), None
        except ValueError as exc:
            return None, str(exc)

    def _qualification(
        self, settings: ManagedSettings | None
    ) -> tuple[list[QualificationRecord], str | None]:
        """The records that apply to the running version and hook settings (D32)."""
        try:
            records = load_qualification(self.config.qualification_file)
        except QualificationError as exc:
            return [], str(exc)
        hooks = None if settings is None else settings.hook_settings_sha256
        return [r for r in records if r.void_reason(self._claude_code, hooks) is None], None

    def _boot(self) -> int:
        return self._boot_clock()

    def _host_now(self) -> datetime:
        """The latest the host's clock can read now, by the time bound; the launcher's own
        clock without one."""
        upper = self._time.upper_ns(self._boot())
        return utc_now() if upper is None else from_unix_ns(upper)

    def _time_summary(self) -> dict[str, Any]:
        instant = self._time.instant(self._boot())
        return {
            "available": instant is not None,
            "bound": None if instant is None else instant.to_dict(),
            "drift_ppm": self._time.drift_ppm,
            "freeze_margin_ns": self.config.freeze_margin_ns,
        }

    def _observe(self, stamp: HostClockStamp) -> bool:
        """Keep the stamp's measurement if it is valid and was made with this incarnation."""
        measurement = stamp.measurement
        if measurement is None or measurement.boot_ns < self._started_boot_ns:
            return False
        if measurement.boot_ns > self._boot():
            return False
        return self._time.add(measurement)

    def _append(
        self,
        kind: str,
        *,
        dispatch_id: str | None = None,
        transition_id: str | None = None,
        session_id: str | None = None,
        detail: Mapping[str, Any] | None = None,
    ) -> int:
        boot = self._boot()
        return self._require_store().append(
            kind,
            launcher_epoch=self.epoch,
            at=utc_now(),
            boot_ns=boot,
            bound=self._time.instant(boot),
            dispatch_id=dispatch_id,
            transition_id=transition_id,
            session_id=session_id,
            detail=detail,
        )

    # --- /l1/hello and lease -----------------------------------------------------------------

    def hello_document(self) -> dict[str, Any]:
        store = self._require_store()
        settings, settings_error = self._settings()
        records, qualification_error = self._qualification(settings)
        return {
            "boot_ns": self._boot(),
            "service": LAUNCHER_SERVICE,
            "instance_id": store.instance_id,
            "epoch": self.epoch,
            "started_at": format_time(self.started_at or utc_now()),
            "project_root": str(self.config.project_root),
            "run_user": self.config.run_user,
            "test_profile": self.config.test_profile,
            "versions": {
                "launcher": RELEASE,
                "claude_code": self._claude_code,
                "managed_settings_sha256": None if settings is None else settings.sha256,
                "hook_settings_sha256": None if settings is None else settings.hook_settings_sha256,
                "landlock_abi": self._landlock_abi,
            },
            "managed_settings_error": settings_error,
            "qualification": [record.to_dict() for record in records],
            "qualification_error": qualification_error,
            "lease": self._lease,
            "time_bound": self._time_summary(),
            "last_command_sequence": store.last_sequence(),
            "last_record_sequence": store.last_record_sequence(),
        }

    def lease(self, document: Mapping[str, Any]) -> dict[str, Any]:
        """The host's lease: refused if it names an earlier epoch of this launcher (fenced)."""
        if document.get("receiver_epoch") != self.epoch:
            raise LauncherRefusalError(
                409,
                ErrorCode.EPOCH_SUPERSEDED,
                "The lease names another epoch of the launcher; send hello again.",
            )
        authorization_epoch = document.get("authorization_epoch")
        host_instance = document.get("host_instance_id")
        if not is_epoch(authorization_epoch) or not is_uuid(host_instance):
            raise LauncherRefusalError(
                400,
                ErrorCode.INVALID_REQUEST,
                "A lease needs authorization_epoch and host_instance_id.",
            )
        stamp = _stamp(document.get("clock"))
        with self._guard:
            self._observe(stamp)
            previous = self._lease
            self._lease = {
                "authorization_epoch": authorization_epoch,
                "host_instance_id": host_instance,
                "at": format_time(utc_now()),
            }
            if previous is None or previous["authorization_epoch"] != authorization_epoch:
                self._append(
                    "host_epoch",
                    detail={
                        "authorization_epoch": authorization_epoch,
                        "host_instance_id": host_instance,
                        "previous": None if previous is None else previous["authorization_epoch"],
                    },
                )
        return {
            "boot_ns": self._boot(),
            "epoch": self.epoch,
            "accepted": True,
            "time_bound": self._time_summary(),
        }

    # --- /l1/commands --------------------------------------------------------------------------

    def command(self, document: Mapping[str, Any]) -> dict[str, Any]:
        """Apply one command once; every copy is answered from its record."""
        try:
            command = LauncherCommand.from_dict(document)
            envelope = command.to_dict()
            canonical_json(envelope)
        except ValueError as exc:
            raise LauncherRefusalError(
                400, ErrorCode.INVALID_REQUEST, f"The command is invalid: {exc}."
            ) from None
        store = self._require_store()
        with self._guard:
            self._observe(command.clock)
            existing = store.command(command.command_id)
            if existing is not None:
                if _content(existing.envelope) != _content(envelope):
                    self.log.warning(
                        "command %s was received again with other content; its record answers",
                        command.command_id,
                    )
                    self._append(
                        "command_conflict",
                        detail={"command_id": command.command_id, "kind": command.kind.value},
                    )
                return {"boot_ns": self._boot(), "receipt": existing.receipt}
            if command.epoch != self.epoch:
                receipt = _receipt(
                    command,
                    ReceiptState.NOT_APPLIED,
                    "epoch_superseded",
                    {"launcher_epoch": self.epoch},
                )
                effect: _Effect | None = None
            else:
                receipt, effect = self._apply(command)
            now = utc_now()
            with store.transaction():
                if effect is not None:
                    effect()
                store.insert_command(envelope, receipt.to_dict(), now)
                self._append(
                    "command",
                    detail={
                        "command_id": command.command_id,
                        "sequence": command.sequence,
                        "kind": command.kind.value,
                        "state": receipt.state.value,
                        "reason": receipt.reason,
                    },
                )
        return {"boot_ns": self._boot(), "receipt": receipt.to_dict()}

    def _apply(self, command: LauncherCommand) -> tuple[CommandReceipt, _Effect | None]:
        if command.kind is LauncherCommandKind.OPEN_DISPATCH:
            return self._open_dispatch(command)
        if command.kind is LauncherCommandKind.CLOSE_DISPATCH:
            return self._close_dispatch(command)
        return _receipt(command, ReceiptState.REFUSED, "not_implemented"), None

    def _open_dispatch(self, command: LauncherCommand) -> tuple[CommandReceipt, _Effect | None]:
        store = self._require_store()
        try:
            grant = DispatchGrant.from_dict(command.payload)
        except ValueError as exc:
            return _receipt(
                command, ReceiptState.REFUSED, "invalid_payload", {"message": str(exc)}
            ), None
        existing = store.get(KIND_DISPATCH, grant.dispatch_id)
        if existing is not None:
            if existing.document.get("grant") == grant.to_dict():
                detail = {
                    "dispatch_id": grant.dispatch_id,
                    "state": existing.state,
                    "opened_by": existing.document.get("command_id"),
                }
                return _receipt(command, ReceiptState.APPLIED, None, detail), None
            return _receipt(
                command,
                ReceiptState.REFUSED,
                "dispatch_conflict",
                {"dispatch_id": grant.dispatch_id},
            ), None
        if grant.mode is not LaunchMode.PRINT:
            return _receipt(
                command, ReceiptState.REFUSED, "mode_unsupported", {"mode": grant.mode.value}
            ), None
        settings, _ = self._settings()
        records, qualification_error = self._qualification(settings)
        qualified = any(r.mode is grant.mode and r.qualified for r in records)
        if not qualified and not self.config.test_profile:
            return _receipt(
                command,
                ReceiptState.REFUSED,
                ErrorCode.RELEASE_GATE_UNQUALIFIED.value,
                {"mode": grant.mode.value, "qualification_error": qualification_error},
            ), None
        checked: CheckedDecision | None = None
        if grant.is_activation:
            try:
                checked = self._verify_activation(grant)
            except DecisionCheckError as exc:
                return _receipt(
                    command, ReceiptState.REFUSED, exc.code.value, {"message": exc.message}
                ), None
            except _EpochSupersededError as exc:
                return _receipt(
                    command, ReceiptState.NOT_APPLIED, "epoch_superseded", {"message": str(exc)}
                ), None
        boot = self._boot()
        reached = self._time.reached(
            to_unix_ns(grant.deadline_at), boot, self.config.freeze_margin_ns
        )
        if reached is None:
            return _receipt(
                command, ReceiptState.REFUSED, ErrorCode.TIME_BOUND_UNAVAILABLE.value
            ), None
        if reached:
            return _receipt(
                command,
                ReceiptState.REFUSED,
                ErrorCode.CUTOFF_PASSED.value,
                {"deadline_at": format_time(grant.deadline_at)},
            ), None
        now = utc_now()
        document = {
            "command_id": command.command_id,
            "grant": grant.to_dict(),
            "opened_at": format_time(now),
            "qualified": qualified,
            "decision_id": None if checked is None else checked.decision.decision_id,
            "signer": None if checked is None else checked.fingerprint,
        }

        def effect() -> None:
            store.put(KIND_DISPATCH, grant.dispatch_id, "open", document, now)
            self._append(
                "dispatch_opened",
                dispatch_id=grant.dispatch_id,
                transition_id=grant.transition_id,
                session_id=grant.session_id,
                detail={
                    "task_id": grant.task_id,
                    "mode": grant.mode.value,
                    "deadline_at": format_time(grant.deadline_at),
                    "prompt_sha256": grant.prompt_sha256,
                    "prompt_bytes": grant.prompt_bytes,
                    "decision_id": document["decision_id"],
                    "qualified": qualified,
                },
            )

        detail = {"dispatch_id": grant.dispatch_id, "state": "open"}
        return _receipt(command, ReceiptState.APPLIED, None, detail), effect

    def _verify_activation(self, grant: DispatchGrant) -> CheckedDecision:
        """Section 6.4 at the launcher, before anything acts on the bytes."""
        try:
            raw = decode_base64(grant.decision, "the decision document", limit=MAX_DECISION_BYTES)
        except ValueError as exc:
            raise DecisionCheckError(ErrorCode.DECISION_INVALID, str(exc)) from None
        checked = check_signed_decision(
            raw,
            grant.signature or "",
            trusted_signers=self.config.trusted_signers_path,
            ssh_keygen=self.config.ssh_keygen,
            now=self._host_now(),
            skew=timedelta(seconds=self.config.clock_skew_seconds),
        )
        lease = self._lease
        epoch = checked.decision.authorization_epoch
        if lease is None or lease["authorization_epoch"] != epoch:
            raise _EpochSupersededError(
                f"the decision belongs to authorization epoch {epoch}, not the current one"
            )
        problems = binding_problems(checked.decision, grant)
        if problems:
            raise DecisionCheckError(
                ErrorCode.DECISION_MISMATCH,
                "the dispatch does not match your signed decision: " + ", ".join(problems),
            )
        return checked

    def _close_dispatch(self, command: LauncherCommand) -> tuple[CommandReceipt, _Effect | None]:
        store = self._require_store()
        payload = command.payload
        dispatch_id = payload.get("dispatch_id")
        if set(payload) != {"dispatch_id"} or not is_uuid(dispatch_id):
            return _receipt(
                command,
                ReceiptState.REFUSED,
                "invalid_payload",
                {"message": "close_dispatch carries exactly its dispatch_id"},
            ), None
        existing = store.get(KIND_DISPATCH, str(dispatch_id))
        if existing is None:
            return _receipt(
                command, ReceiptState.REFUSED, "dispatch_unknown", {"dispatch_id": dispatch_id}
            ), None
        detail = {"dispatch_id": dispatch_id, "state": "closed"}
        if existing.state == "closed":
            return _receipt(command, ReceiptState.APPLIED, None, detail), None
        now = utc_now()
        closed = {
            **existing.document,
            "closed_at": format_time(now),
            "closed_by": command.command_id,
        }

        def effect() -> None:
            store.put(KIND_DISPATCH, existing.object_id, "closed", closed, now)
            self._append(
                "dispatch_closed",
                dispatch_id=existing.object_id,
                transition_id=existing.document.get("grant", {}).get("transition_id"),
                detail={"command_id": command.command_id},
            )

        return _receipt(command, ReceiptState.APPLIED, None, detail), effect

    def command_status(self, command_id: str) -> dict[str, Any]:
        row = self._require_store().command(command_id)
        if row is None:
            raise LauncherRefusalError(
                404, ErrorCode.INVALID_REQUEST, f"No command with id {command_id} was received."
            )
        return {"boot_ns": self._boot(), "receipt": row.receipt}

    # --- reads ---------------------------------------------------------------------------------

    def dispatch_document(self, dispatch_id: str) -> dict[str, Any]:
        store = self._require_store()
        row = store.get(KIND_DISPATCH, dispatch_id)
        if row is None:
            raise LauncherRefusalError(
                404, ErrorCode.INVALID_REQUEST, f"No dispatch with id {dispatch_id} was opened."
            )
        records = store.records(dispatch_id=dispatch_id, limit=MAX_DISPATCH_RECORDS)
        return {
            "boot_ns": self._boot(),
            "dispatch": _public(row),
            "records": [record.to_dict() for record in records],
        }

    def transition_document(self, transition_id: str) -> dict[str, Any]:
        store = self._require_store()
        row = store.get(KIND_TRANSITION, transition_id)
        records = store.records(transition_id=transition_id, limit=MAX_DISPATCH_RECORDS)
        return {
            "boot_ns": self._boot(),
            "transition": {
                "transition_id": transition_id,
                "state": NOT_RECEIVED if row is None else row.state,
                "document": None if row is None else row.document,
            },
            "records": [record.to_dict() for record in records],
        }

    def extension_document(self, decision_id: str) -> dict[str, Any]:
        row = self._require_store().get(KIND_EXTENSION, decision_id)
        return {
            "boot_ns": self._boot(),
            "extension": {
                "decision_id": decision_id,
                "state": NOT_RECEIVED if row is None else row.state,
                "document": None if row is None else row.document,
            },
        }

    def state_document(
        self,
        *,
        after: int,
        limit: int,
        dispatch_id: str | None,
        transition_id: str | None,
        since: datetime | None,
    ) -> dict[str, Any]:
        store = self._require_store()
        records = store.records(
            after=after,
            limit=limit,
            dispatch_id=dispatch_id,
            transition_id=transition_id,
            since=since,
        )
        return {
            "boot_ns": self._boot(),
            "epoch": self.epoch,
            "records": [record.to_dict() for record in records],
            "last_sequence": store.last_record_sequence(),
        }

    def context_document(self, session_id: str | None) -> dict[str, Any]:
        """What a session would load beyond the brief and Claude Code's own system prompt,
        and, for an existing session, its history head (section 6.4)."""
        settings, _ = self._settings()
        records, _ = self._qualification(settings)
        builtin = next(
            (
                record.builtin_tools_sha256
                for record in records
                if record.mode is LaunchMode.PRINT and record.builtin_tools_sha256 is not None
            ),
            None,
        )
        return {
            "boot_ns": self._boot(),
            "claude_code": self._claude_code,
            "builtin_tools_sha256": builtin,
            "instructions": [],
            "skills": [],
            "mcp_servers": [],
            "agents": [],
            "output_style": "default",
            "managed_hooks": MANAGED_HOOKS,
            "added_context": [],
            "session": None if session_id is None else self._session_context(session_id),
        }

    def _session_context(self, session_id: str) -> dict[str, Any]:
        store = self._require_store()
        try:
            home = self.config.run_user_home()
        except ValueError as exc:
            raise LauncherRefusalError(503, ErrorCode.SESSION_UNAVAILABLE, f"{exc}.") from None
        path = transcript_path(home, str(self.config.project_root), session_id)
        with self._guard:
            row = store.get(KIND_SESSION, session_id)
            if row is not None and isinstance(row.document.get("history"), dict):
                return {
                    "session_id": session_id,
                    "present": path.is_file(),
                    "history": row.document["history"],
                }
            try:
                head = transcript_head(path)
            except (OSError, ValueError) as exc:
                raise LauncherRefusalError(
                    503, ErrorCode.SESSION_UNAVAILABLE, f"The transcript cannot be read: {exc}."
                ) from None
            if head is None:
                return {"session_id": session_id, "present": False, "history": None}
            history = HistoryHead(HistoryKind.PINNED_AT_ENROLLMENT, head.sha256, head.through)
            now = utc_now()
            with store.transaction():
                store.put(
                    KIND_SESSION,
                    session_id,
                    "pinned",
                    {
                        "history": history.to_dict(),
                        "pinned_at": format_time(now),
                        "bytes": head.size,
                        "entries": head.entries,
                    },
                    now,
                )
                self._append(
                    "session_enrolled",
                    session_id=session_id,
                    detail={
                        "kind": history.kind.value,
                        "sha256": head.sha256,
                        "through": head.through,
                        "bytes": head.size,
                        "entries": head.entries,
                    },
                )
        self.log.info("session %s enrolled, its history pinned (%s)", session_id, head.sha256)
        return {"session_id": session_id, "present": True, "history": history.to_dict()}

    def _require_store(self) -> LauncherStore:
        if self._store is None:
            raise RuntimeError("the launcher is not started")
        return self._store


# --- the check report (orbital-launcher check) ---------------------------------------------------


def check_report(config: LauncherConfig) -> tuple[bool, dict[str, Any]]:
    """What ``orbital-launcher check`` reports, and whether the launcher may start: the test
    profile, the record of qualification and which records apply, Landlock's ABI, the
    delegated cgroup, the owner, mode and digest of every protected path, and that none lies
    under the project root (S-LG2, D32)."""
    problems: list[str] = []
    try:
        config.check_placement()
        placement = "no protected path lies under the project root"
    except PlacementError as exc:
        placement = str(exc)
        problems.append(placement)
    probe = {
        **TOOL_ENVIRONMENT,
        "HOME": str(config.runtime_dir if config.runtime_dir.is_dir() else Path("/nonexistent")),
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_UPDATES": "1",
    }
    version = claude_version(config.claude_bin, probe)
    if version is None:
        problems.append(f"the pinned Claude Code at {config.claude_bin} reports no version")
    try:
        settings = read_managed_settings(config.managed_settings_path)
        settings_error = None
    except ValueError as exc:
        settings, settings_error = None, str(exc)
    if settings is None:
        problems.append(
            settings_error or f"there are no managed settings at {config.managed_settings_path}"
        )
    hooks = None if settings is None else settings.hook_settings_sha256
    try:
        records = load_qualification(config.qualification_file)
        qualification_error = None
    except QualificationError as exc:
        records, qualification_error = (), str(exc)
    if not config.trusted_signers_path.is_file():
        problems.append(f"there are no trusted signers at {config.trusted_signers_path}")
    try:
        home: str | None = str(config.run_user_home())
    except ValueError as exc:
        home = None
        problems.append(str(exc))
    abi = landlock_abi()
    if abi is None:
        problems.append("Landlock is not available on this kernel")
    report = {
        "service": LAUNCHER_SERVICE,
        "release": RELEASE,
        "release_copy": str(release_copy_dir()),
        "test_profile": config.test_profile,
        "project_root": str(config.project_root),
        "run_user": config.run_user,
        "run_user_home": home,
        "listener": f"{config.bind}:{config.port}",
        "exec_url": config.exec_url,
        "cgroup": _path_facts(config.cgroup),
        "allow_other_credential": config.allow_other_credential,
        "claude_code": version,
        "landlock_abi": abi,
        "managed_settings": {
            "path": str(config.managed_settings_path),
            "sha256": None if settings is None else settings.sha256,
            "hook_settings_sha256": hooks,
            "error": settings_error,
        },
        "qualification": {
            "path": str(config.qualification_file),
            "error": qualification_error,
            "records": [
                {**record.to_dict(), "void": record.void_reason(version, hooks)}
                for record in records
            ],
        },
        "protected_paths": {
            name: _path_facts(path) for name, path in config.protected_paths().items()
        },
        "placement": placement,
        "problems": problems,
    }
    return not problems, report


def binding_problems(decision: OperatorDecision, grant: DispatchGrant) -> list[str]:
    """What in an activation's dispatch differs from your signed decision (section 6.4, D28):
    the verdict and operation, the transition, engagement, thread, target, first task, the
    prompt (the brief), the deadline (never after the signed cutoff) and the context."""
    problems = []
    if decision.verdict is not DecisionVerdict.APPROVE or not decision.operation.is_transition:
        problems.append("operation")
    if decision.transition_id != grant.transition_id:
        problems.append("transition_id")
    if decision.engagement_id != grant.engagement_id:
        problems.append("engagement_id")
    source = decision.source
    if source is not None and source.codex_thread_id != grant.codex_thread_id:
        problems.append("codex_thread_id")
    target = decision.target
    if target is None or target.session_id != grant.session_id:
        problems.append("session_id")
    elif target.fresh != grant.fresh_session:
        problems.append("fresh_session")
    first = decision.first_task
    if first is None or first.task_id != grant.task_id:
        problems.append("task_id")
    elif grant.deadline_at > first.execution_cutoff_at:
        problems.append("deadline_at")
    if decision.brief_sha256 != grant.prompt_sha256 or decision.brief_bytes != grant.prompt_bytes:
        problems.append("prompt")
    context = decision.context
    if context is None or context.digest() != grant.context_sha256:
        problems.append("context")
    return problems


def _receipt(
    command: LauncherCommand,
    state: ReceiptState,
    reason: str | None = None,
    detail: Mapping[str, Any] | None = None,
) -> CommandReceipt:
    return CommandReceipt(command.command_id, command.kind.value, state, reason, dict(detail or {}))


def _stamp(value: object) -> HostClockStamp:
    try:
        return HostClockStamp.from_dict(value)
    except ValueError as exc:
        raise LauncherRefusalError(
            400, ErrorCode.INVALID_REQUEST, f"The clock stamp is invalid: {exc}."
        ) from None


def _content(envelope: Mapping[str, Any]) -> dict[str, Any]:
    """A command without its clock stamp, which every exchange renews."""
    return {key: value for key, value in envelope.items() if key != "clock"}


def _public(row: ObjectRow) -> dict[str, Any]:
    """A dispatch as ``GET /l1/dispatches/<id>`` shows it: the signed bytes stay in the
    record, named by their decision id."""
    document = dict(row.document)
    grant = dict(document.get("grant") or {})
    if grant.get("decision") is not None:
        grant["decision"] = "(signed bytes, kept)"
        grant["signature"] = "(kept)"
    document["grant"] = grant
    return {**row.to_dict(), "document": document}


def _path_facts(path: Path) -> dict[str, Any]:
    """Owner, mode and, for a regular file, the SHA-256 of a protected path."""
    facts: dict[str, Any] = {"path": str(path)}
    try:
        info = path.lstat()
    except OSError as exc:
        facts["error"] = exc.strerror or str(exc)
        return facts
    facts["uid"] = info.st_uid
    facts["gid"] = info.st_gid
    facts["mode"] = f"{stat.S_IMODE(info.st_mode):04o}"
    facts["type"] = (
        "symlink"
        if stat.S_ISLNK(info.st_mode)
        else "directory"
        if stat.S_ISDIR(info.st_mode)
        else "file"
        if stat.S_ISREG(info.st_mode)
        else "other"
    )
    if stat.S_ISREG(info.st_mode):
        digest = hashlib.sha256()
        try:
            with path.open("rb") as handle:
                while chunk := handle.read(HASH_CHUNK):
                    digest.update(chunk)
            facts["sha256"] = digest.hexdigest()
        except OSError as exc:
            facts["error"] = exc.strerror or str(exc)
    return facts
