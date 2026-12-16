"""``orbital-host``'s lifecycle: start-up in the order of R1a section 8.6, upkeep, shutdown.

Start-up refuses a placement under the agent sandboxes' mounts, then takes the host lock (a
second host service refuses to start, D8), opens and migrates the store (a newer store is
refused), verifies every recorded decision against your trusted signers as of its own time (a
decision that no longer verifies opens an ``integrity_failure`` hold), begins a new
authorization epoch (superseding decisions the last one left unapplied) and only then serves:
the agent gateway, the operator socket and the upkeep of the launcher, executor and relay links
(``hello``, then a lease at least every 2 s, and the relay's attestation reports).

R2 (section 6.2): the executor's two event streams are read by threads of their own
(:class:`StateStream`, :class:`ProgressRelay`), and each task's reports are judged every second
from the executor's statement of its dispatch, on a thread of its own so that no executor read
delays a lease. A reply whose forward the executor has not confirmed is followed by the
forwarder, every second on a thread of its own as well (R2 section 6.3,
:meth:`SessionAuthority.forward_replies`). The reports thread also attempts a passive
checkpoint of the host store every few seconds and measures the store after it (R2 section
6.6, D20, :meth:`SessionAuthority.checkpoint_store`).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Mapping
from datetime import timedelta
from typing import Any

from orbital_core.bridges.auth.shared_key import SharedKey
from orbital_core.bridges.models.event_page import MAX_WAIT_SECONDS
from orbital_core.bridges.models.hold_kind import HoldKind
from orbital_core.bridges.models.utils import utc_now
from orbital_core.bridges.utils import credential_texts, read_secret_file
from orbital_core.host.agent_server import AgentServer
from orbital_core.host.authority_store import AuthorityStore, DecisionRow
from orbital_core.host.authorization_epoch import begin_epoch
from orbital_core.host.codex_link import CodexLink
from orbital_core.host.decision_verifier import DecisionRefusedError, DecisionVerifier
from orbital_core.host.event_log import FINAL_NOTICE_SECONDS, DispatchReports
from orbital_core.host.executor_link import ExecutorLink, ExecutorStream, StateStream
from orbital_core.host.host_config import HostConfig
from orbital_core.host.host_lock import HostLock
from orbital_core.host.launcher_link import LauncherLink
from orbital_core.host.operator_server import OperatorServer
from orbital_core.host.progress_relay import ProgressRelay
from orbital_core.host.recovery_reconciler import ReconcilingAuthority
from orbital_core.host.report_capacity import CHECKPOINT_SECONDS, CapacitySizes, StoreMeter
from orbital_core.host.session_authority import SessionAuthority
from orbital_core.host.utils import ComponentLink, HostClock, LinkClient, LinkError

RELEASE = "R2"
# Leases are renewed at least every 2 s (section 6.6); the upkeep runs twice as often.
UPKEEP_INTERVAL_SECONDS = 1.0
# A stream read's socket timeout: the executor's longest wait and this margin (R2 section 6.2).
STREAM_TIMEOUT_MARGIN_SECONDS = 5.0


class HostStartError(Exception):
    """The host service cannot start; nothing was served."""


class HostService:
    """Owns the lock, the store, the authority, both servers and the link upkeep."""

    def __init__(self, config: HostConfig, *, log: logging.Logger | None = None) -> None:
        self.config = config
        self.log = log or logging.getLogger("orbital.host")
        self._lock = HostLock(config.lock_path)
        self._store: AuthorityStore | None = None
        self._authority: SessionAuthority | None = None
        self._links: list[ComponentLink] = []
        self._executor: ExecutorLink | None = None
        self._state_stream: StateStream | None = None
        self._streams: list[ExecutorStream] = []
        self._agent: AgentServer | None = None
        self._operator: OperatorServer | None = None
        self._threads: list[threading.Thread] = []
        self._stopping = threading.Event()
        self._stopped = threading.Event()
        self._reported_down: set[str] = set()

    @property
    def authority(self) -> SessionAuthority:
        if self._authority is None:
            raise RuntimeError("the host service has not started")
        return self._authority

    @property
    def agent_port(self) -> int:
        if self._agent is None:
            raise RuntimeError("the host service has not started")
        return self._agent.port

    def start(self) -> None:
        """Start in section 8.6's order; raise on the first step that cannot be taken."""
        config = self.config
        config.check_placement()
        config.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._lock.acquire()
        try:
            self._start_locked()
        except BaseException:
            self._close()
            raise

    def _start_locked(self) -> None:
        config = self.config
        keys, key_texts = self._read_keys()
        store = AuthorityStore.open(config.store_path, release=RELEASE)
        self._store = store
        verifier = DecisionVerifier(
            config.trusted_signers_path,
            config.ssh_keygen,
            skew=timedelta(seconds=config.clock_skew_seconds),
        )
        failures = self._verify_recorded(store, verifier)
        epoch = begin_epoch(store, utc_now())
        clock = HostClock(config.clock_error_bound_ns)
        timeout = config.link_timeout_seconds
        launcher = LauncherLink(
            LinkClient("launcher", config.launcher_url, keys["launcher"], timeout_seconds=timeout),
            clock,
            store,
        )
        executor = ExecutorLink(
            LinkClient("executor", config.executor_url, keys["executor"], timeout_seconds=timeout),
            clock,
            store,
        )
        relay = CodexLink(
            LinkClient("relay", config.relay_url, keys["relay"], timeout_seconds=timeout),
            clock,
            store,
        )
        self._links = [launcher, executor, relay]
        self._executor = executor
        authority = ReconcilingAuthority(
            store,
            epoch,
            verifier,
            launcher=launcher,
            executor=executor,
            relay=relay,
            clock_skew_seconds=config.clock_skew_seconds,
            retained_tasks=config.retained_tasks,
            capacity=CapacitySizes.of(config.event_store_limit, config.event_bounds),
            deferred_task_max_seconds=config.deferred_task_max_seconds,
            meter=StoreMeter(
                store, limit=config.store_physical_limit, floor=config.store_free_space_min
            ),
            key_texts=key_texts,
        )
        self._authority = authority
        # R2 section 6.2: each stream's reader has a link client of its own (D29).
        stream_timeout = MAX_WAIT_SECONDS + STREAM_TIMEOUT_MARGIN_SECONDS
        state_stream = StateStream(
            LinkClient(
                "executor-stream",
                config.executor_url,
                keys["executor"],
                timeout_seconds=stream_timeout,
            ),
            authority.ingest_events,
            authority.events.cursor,
        )
        progress_relay = ProgressRelay(
            LinkClient(
                "executor-progress",
                config.executor_progress_url,
                keys["executor"],
                timeout_seconds=stream_timeout,
            ),
            authority.ingest_events,
            authority.events.cursor,
        )
        self._state_stream = state_stream
        self._streams = [state_stream, progress_relay]
        for row, reason in failures:
            authority.open_hold(
                HoldKind.INTEGRITY_FAILURE,
                f"recorded decision {row.decision_id} no longer verifies: {reason}",
                engagement_id=row.engagement_id,
                transition_id=row.transition_id,
            )
        self._upkeep()
        # Sections 6.6 and 8.6: what the previous epoch left (past event 1, and every
        # dispatch it carried) is reconciled from the launcher's record before the servers
        # take anything; a restore of the store detected at the first hello applies 6.6's
        # restore rule.
        authority.resume_transitions()
        self._agent = AgentServer(
            (config.agent_host, config.agent_port),
            authority,
            log=self.log,
            max_request_bytes=config.max_request_bytes,
            socket_timeout_seconds=config.socket_timeout_seconds,
            max_waiters=config.event_bounds.max_waiters,
        )
        self._operator = OperatorServer(
            config.socket_path,
            authority,
            log=self.log,
            socket_timeout_seconds=config.socket_timeout_seconds,
        )
        with store.transaction():
            store.record(
                "host_started",
                utc_now(),
                epoch=epoch.value,
                subject=epoch.host_instance_id,
                detail={
                    "release": RELEASE,
                    "store_id": store.store_id,
                    "agent_address": f"{config.agent_host}:{self._agent.port}",
                    "integrity_failures": len(failures),
                },
            )
        for name, target in (
            ("orbital-host-agent", self._agent.serve_forever),
            ("orbital-host-operator", self._operator.serve_forever),
            ("orbital-host-upkeep", self._upkeep_loop),
            ("orbital-host-reports", self._reports_loop),
            ("orbital-host-replies", self._replies_loop),
        ):
            thread = threading.Thread(target=target, name=name, daemon=True)
            thread.start()
            self._threads.append(thread)
        for stream in self._streams:
            stream.start()
        self.log.info(
            "orbital-host serving: agent %s:%d, operator socket %s, epoch started",
            config.agent_host,
            self._agent.port,
            config.socket_path,
        )

    def _read_keys(self) -> tuple[dict[str, SharedKey], tuple[str, ...]]:
        """The component keys, and each key's texts, which the authority's credential
        guard checks submissions for (R2 section 6.7): as its file holds it, and its
        bytes' own base64url form (:func:`credential_texts`, the client's and the
        executor's rule). A :class:`SharedKey` keeps only its bytes."""
        keys = {}
        texts: list[str] = []
        for name, path in self.config.key_files().items():
            try:
                text = read_secret_file(path, f"the {name} key")
                keys[name] = SharedKey.from_text(text)
                texts.extend(credential_texts(keys[name].secret, text))
            except (OSError, ValueError) as exc:
                raise HostStartError(f"the {name} key cannot be read from {path}: {exc}") from None
        return keys, tuple(texts)

    def _verify_recorded(
        self, store: AuthorityStore, verifier: DecisionVerifier
    ) -> list[tuple[DecisionRow, str]]:
        """Every recorded decision, verified again as of its own time (section 8.6)."""
        failures = []
        for row in store.decisions():
            try:
                verifier.verify_recorded(row)
            except DecisionRefusedError as exc:
                self.log.error("recorded decision %s no longer verifies", row.decision_id)
                failures.append((row, exc.message))
        return failures

    def serve_forever(self) -> None:
        """Block until :meth:`stop`."""
        self._stopped.wait()

    def stop(self) -> None:
        """Stop serving, record the stop and release the lock."""
        if self._stopping.is_set():
            return
        self._stopping.set()
        # The stream readers ingest nothing more once stopped; a read in flight ends within
        # its wait, its answer unused.
        for stream in self._streams:
            stream.stop()
        for server in (self._agent, self._operator):
            if server is not None:
                server.shutdown()
        for thread in self._threads:
            if thread is not threading.current_thread():
                thread.join(timeout=10)
        if self._authority is not None:
            # Every dispatcher ends at its next step, before the store closes; what they
            # carried stays as recorded, for the next start to reconcile (section 8.6).
            self._authority.close()
        self._close()
        self._stopped.set()

    def _close(self) -> None:
        for server in (self._agent, self._operator):
            if server is not None:
                server.server_close()
        store = self._store
        authority = self._authority
        if store is not None:
            if authority is not None:
                try:
                    with store.transaction():
                        now = utc_now()
                        store.stop_epoch(authority.epoch.value, now)
                        store.record(
                            "host_stopped",
                            now,
                            epoch=authority.epoch.value,
                            subject=authority.epoch.host_instance_id,
                            detail={},
                        )
                except Exception:  # the stop proceeds even if it cannot be recorded
                    self.log.exception("could not record the stop")
            store.close()
        self._lock.release()

    def _upkeep_loop(self) -> None:
        while not self._stopping.wait(UPKEEP_INTERVAL_SECONDS):
            try:
                self._upkeep()
            except Exception:  # the upkeep keeps running; each failure is logged
                self.log.exception("link upkeep failed")

    def _upkeep(self) -> None:
        """One round: each link's hello (when it has none or the component restarted) and its
        lease; then the attestation consumptions the relay has not acknowledged, and, when the
        launcher link (re)connected, the open engagement's worker skill (R2 section 7.2)."""
        authority = self._authority
        if authority is None:
            return
        epoch = authority.epoch
        launcher_connected = False
        for link in self._links:
            try:
                connecting = link.facts is None or not link.up
                if connecting:
                    link.hello()
                link.lease(epoch.value, epoch.host_instance_id)
            except LinkError as exc:
                link.mark_down()
                if link.name not in self._reported_down:
                    self._reported_down.add(link.name)
                    self.log.info("the %s link is down: %s", link.name, exc)
                continue
            if connecting and link.name == "launcher":
                launcher_connected = True
            if link.name in self._reported_down:
                self._reported_down.discard(link.name)
                self.log.info("the %s link is up", link.name)
        # Section 8.6, disk pressure: the host's own store probed, as each component
        # probes its own at the lease.
        authority.store.probe()
        if authority.store.unreported_attestation_uses():
            authority.report_attestations()
        if launcher_connected:
            # R2 section 7.2: registered "on first connection" for an engagement created
            # before R2, and taken again as the launcher holds it after it restarted.
            authority.launcher_connected()

    def _reports_loop(self) -> None:
        checkpoint_due = 0.0
        while not self._stopping.wait(UPKEEP_INTERVAL_SECONDS):
            try:
                self._judge_reports()
            except Exception:  # the judgement keeps running; each failure is logged
                self.log.exception("the judgement of task reports failed")
            # R2 section 6.6: a task deferred too long closes even with no dispatch thread.
            authority = self._authority
            if authority is None:
                continue
            try:
                authority.expire_deferrals()
            except Exception:  # the sweep keeps running; each failure is logged
                self.log.exception("the sweep of deferred tasks failed")
            # R2 section 6.1: while a link is down, the host's clock observes the deadlines.
            try:
                authority.deadlines_by_host_clock()
            except Exception:  # the sweep keeps running; each failure is logged
                self.log.exception("the deadlines observed by the host's clock failed")
            # R2 section 6.6: after a restart the executor's grants are reconciled by their ids
            # before anything is dispatched; the grants no task uses are cancelled until
            # answered.
            try:
                authority.reconcile_grants()
                authority.send_cancellations()
            except Exception:  # the sweep keeps running; each failure is logged
                self.log.exception("the executor grants' reconciliation or cancellation failed")
            # R2 section 6.6 (D20): a passive checkpoint of the store, then its measurement;
            # below the free-space floor, the processes holding the store open are named.
            if time.monotonic() >= checkpoint_due:
                checkpoint_due = time.monotonic() + CHECKPOINT_SECONDS
                try:
                    authority.checkpoint_store()
                except Exception:  # the checkpoints keep running; each failure is logged
                    self.log.exception("the host store's checkpoint or measurement failed")

    def _replies_loop(self) -> None:
        while not self._stopping.wait(UPKEEP_INTERVAL_SECONDS):
            authority = self._authority
            if authority is None:
                continue
            try:
                authority.forward_replies()
            except Exception:  # the forwarder keeps running; each failure is logged
                self.log.exception("the forwarding of replies failed")

    def _judge_reports(self) -> None:
        """R2 section 6.2: each stream the event log names, judged from the executor's
        statement of the task's dispatch (none while the executor link is down) and from
        whether the state stream delivered in the last 30 s. The statement also shows whether
        the exec service began its deadline action (``deadline_reached``, section 6.1)."""
        authority = self._authority
        executor = self._executor
        state_stream = self._state_stream
        if authority is None or executor is None or state_stream is None:
            return
        events = authority.events
        delivering = state_stream.delivered_within(FINAL_NOTICE_SECONDS)
        for chosen in events.streams_to_read():
            if self._stopping.is_set():
                return
            found, read = self._read_dispatch(executor, chosen.dispatch_id)
            try:
                authority.executor_deadline(chosen.task_id, found)
            except Exception:  # the judgement goes on; each failure is logged
                self.log.exception("the executor's deadline of task %s failed", chosen.task_id)
            events.judge(
                chosen.task_id,
                read,
                delivering=delivering,
                after_termination=chosen.after_termination,
            )

    @staticmethod
    def _read_dispatch(
        executor: ExecutorLink, dispatch_id: str
    ) -> tuple[dict[str, Any] | None, DispatchReports]:
        """The executor's statement of one dispatch (``None`` when unreachable or not held)
        and its ``reports``: unreachable, a dispatch it does not hold, or the window, its
        counts and the final notice once written."""
        if not executor.up:
            return None, DispatchReports(reachable=False)
        try:
            found = executor.dispatch(dispatch_id)
        except LinkError:
            return None, DispatchReports(reachable=False)
        reports = None if found is None else found.get("reports")
        return found, DispatchReports(
            reachable=True,
            known=found is not None,
            reports=reports if isinstance(reports, Mapping) else None,
        )
