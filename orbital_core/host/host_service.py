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

R3 adds the monitor interface (R3 section 9, D15). The monitor key is read with the link keys,
before the store, so that a bad key refuses the start before anything is served; the first
start creates it. The store keeps its SHA-256, and the timeline records every start whose key
is not the stored one, the first start's included. After
:meth:`SessionAuthority.resume_transitions` the command ledger settles what the previous epoch
left, the channel hub computes its sections, and only then does the monitor server serve, on a
loopback address and a thread of its own (``orbital-host-monitor``). :meth:`HostService.stop`
ends every waiting monitor read and every kept-alive monitor connection.

The terminals (R3 sections 6.1, 6.2 and 6.10, D9): after
:meth:`SessionAuthority.resume_transitions` the launcher's terminals are seeded from its hello
(when the link has one), so that the first request is checked against them, and are then
followed from the launcher's record on a thread of their own (``orbital-host-terminals``),
each page handed to the authority (:meth:`SessionAuthority.terminal_page`); the relay's are
read every second on another (``orbital-host-relay-terminals``). The command ledger applies the
terminal commands and the mode change (:class:`TerminalRoutes`), registered before it starts;
the hub shows the terminals and the engagement's execution mode as stored; the monitor forwards
each terminal's reads to its owner (:class:`ForwardedTerminalReads`), and the operator socket
serves the mode (:class:`ExecutionModes`). The reports thread also closes the executor's
process dispatches whose terminals ended (:meth:`SessionAuthority.close_processes`).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping
from datetime import timedelta
from typing import Any

from orbital_core.bridges.auth.shared_key import SharedKey
from orbital_core.bridges.installation.utils import InstallationError, package_version
from orbital_core.bridges.models.event_page import MAX_WAIT_SECONDS
from orbital_core.bridges.models.execution_mode import ExecutionMode
from orbital_core.bridges.models.hold_kind import HoldKind
from orbital_core.bridges.models.utils import utc_now
from orbital_core.bridges.utils import credential_texts, read_secret_file
from orbital_core.host.agent_server import AgentServer
from orbital_core.host.authority_store import AuthorityStore, DecisionRow, TurnRow
from orbital_core.host.authorization_epoch import begin_epoch
from orbital_core.host.channel_hub import (
    ChannelHub,
    TerminalOffsets,
    binding_view,
    claude_terminals,
    codex_terminals,
    link_lost,
)
from orbital_core.host.codex_link import CodexLink, RelayTerminalFollower, RelayTerminals
from orbital_core.host.command_ledger import CommandLedger
from orbital_core.host.decision_verifier import DecisionRefusedError, DecisionVerifier
from orbital_core.host.event_log import FINAL_NOTICE_SECONDS, DispatchReports
from orbital_core.host.executor_link import ExecutorLink, ExecutorStream, StateStream
from orbital_core.host.host_config import HostConfig
from orbital_core.host.host_lock import HostLock
from orbital_core.host.launcher_link import LauncherLink, LauncherTerminals, TerminalFollower
from orbital_core.host.messages.hello import SandboxEntry, SandboxRole, Versions
from orbital_core.host.messages.selection_view import SelectionView
from orbital_core.host.messages.task_binding_view import TaskBindingView
from orbital_core.host.messages.terminal_state import TerminalState
from orbital_core.host.monitor_key import MonitorKeyFile, load_monitor_key
from orbital_core.host.monitor_request_handler import ForwardedTerminalReads
from orbital_core.host.monitor_server import MonitorServer
from orbital_core.host.operator_request_handler import ExecutionModes
from orbital_core.host.operator_server import OperatorServer
from orbital_core.host.progress_relay import ProgressRelay
from orbital_core.host.recovery_reconciler import ReconcilingAuthority
from orbital_core.host.report_capacity import CHECKPOINT_SECONDS, CapacitySizes, StoreMeter
from orbital_core.host.session_authority import SessionAuthority
from orbital_core.host.terminal_routes import LIVE_TURNS_READ, TerminalRoutes
from orbital_core.host.utils import ComponentLink, HostClock, LinkClient, LinkError

RELEASE = "R3"
# Leases are renewed at least every 2 s (section 6.6); the upkeep runs twice as often.
UPKEEP_INTERVAL_SECONDS = 1.0
# A stream read's socket timeout: the executor's longest wait and this margin (R2 section 6.2).
STREAM_TIMEOUT_MARGIN_SECONDS = 5.0


class HostStartError(Exception):
    """The host service cannot start; nothing was served."""


class _MonitorSources:
    """What the monitor shows beside the store's rows (R3 sections 6.1 and 9.2): the selection,
    the open tasks, the versions, the configured sandboxes and the terminals, each read when
    asked, from the authority, the store, the links' last ``hello``, the configuration and the
    terminal followers' views (*launcher_terminals*, *relay_terminals*), with the output
    offsets the host's forwarded reads saw (*offsets*)."""

    def __init__(
        self,
        authority: SessionAuthority,
        store: AuthorityStore,
        links: Mapping[str, ComponentLink],
        config: HostConfig,
        *,
        launcher_terminals: Callable[[], LauncherTerminals | None],
        relay_terminals: Callable[[], RelayTerminals | None],
        offsets: TerminalOffsets,
    ) -> None:
        self._authority = authority
        self._store = store
        self._links = links
        self._config = config
        self._launcher_terminals = launcher_terminals
        self._relay_terminals = relay_terminals
        self._offsets = offsets
        self._orbital = _package_version()

    def selection(self) -> SelectionView:
        """The authority's selection snapshot, with the open engagement's execution mode as the
        store keeps it (R3 D9: ``headless`` until it is switched). A switch's activation (plan
        section 6.5) is R3-04d's."""
        snapshot = self._authority.snapshot()
        engagement_id = snapshot.engagement_id
        mode = (
            ExecutionMode.HEADLESS
            if engagement_id is None
            else self._store.execution_mode(engagement_id)
        )
        return SelectionView.from_snapshot(snapshot, mode, None)

    def bindings(self) -> tuple[TaskBindingView, ...]:
        """The open engagement's tasks not yet settled, oldest first."""
        engagement = self._store.open_engagement()
        if engagement is None:
            return ()
        tasks = self._store.open_tasks(engagement.engagement_id)
        return tuple(binding_view(task) for task in tasks)

    def versions(self) -> Versions:
        """The package's version as this process read it at start, the host's release, and
        what each component reported in its last ``hello`` while its link is up; each is
        ``None`` while unknown or unreachable."""
        launcher = self._reported("launcher")
        relay = self._reported("relay")
        return Versions(
            orbital=self._orbital,
            host=RELEASE,
            launcher=_version_text(launcher, "launcher"),
            executor=_version_text(self._reported("executor"), "executor"),
            relay=_version_text(relay, "relay"),
            claude_cli=_version_text(launcher, "claude_code"),
            codex_cli=_version_text(relay, "codex"),
        )

    def sandboxes(self) -> tuple[SandboxEntry, ...]:
        """The three configured sandboxes, by their links' addresses. No component reports a
        sandbox name in its ``hello``, so none has one."""
        config = self._config
        return (
            SandboxEntry(SandboxRole.LAUNCH, config.launcher_url, None),
            SandboxEntry(SandboxRole.WORKER, config.executor_url, None),
            SandboxEntry(SandboxRole.CODEX, config.relay_url, None),
        )

    def terminals(self) -> tuple[TerminalState, ...]:
        """Claude's terminals from the launcher's view, then Codex's from the relay's (R3
        section 6.1), as the host shows them now; while a link is lost, its terminals keep
        their last state, ``connection_lost``."""
        claude = claude_terminals(
            self._launcher_terminals(),
            lost=link_lost(self._links["launcher"]),
            selection=self.selection(),
            turns_of=self._turns_of,
            offsets=self._offsets,
        )
        codex = codex_terminals(self._relay_terminals(), lost=link_lost(self._links["relay"]))
        return (*claude, *codex)

    def _turns_of(self, terminal_id: str) -> list[TurnRow]:
        """The terminal's :data:`LIVE_TURNS_READ` most recent turns, the most recently opened
        first, as the terminal routes read them for its live ones."""
        return self._store.turns_of_terminal(terminal_id, LIVE_TURNS_READ)

    def _reported(self, name: str) -> Mapping[str, Any]:
        """The ``versions`` of link *name*'s last ``hello`` while the link is up, else
        nothing."""
        link = self._links[name]
        facts = link.facts
        if facts is None or not link.up:
            return {}
        versions = facts.document.get("versions")
        return versions if isinstance(versions, Mapping) else {}


def _package_version() -> str | None:
    """ORBITAL's version, or ``None`` when it cannot be read."""
    try:
        return package_version()
    except InstallationError:
        return None


def _version_text(versions: Mapping[str, Any], key: str) -> str | None:
    """*key*'s entry of *versions* when it is a non-blank string, else ``None``."""
    value = versions.get(key)
    return value if isinstance(value, str) and value.strip() else None


class HostService:
    """Owns the lock, the store, the authority, the agent, operator and monitor servers, the
    monitor's command ledger and channel hub, the terminal followers, and the link upkeep."""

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
        self._ledger: CommandLedger | None = None
        self._hub: ChannelHub | None = None
        self._monitor: MonitorServer | None = None
        self._followers: list[TerminalFollower | RelayTerminalFollower] = []
        self._threads: list[threading.Thread] = []
        self._stopping = threading.Event()
        self._stopped = threading.Event()
        # The links the upkeep reported down and has not leased since; each says
        # hello again before its next lease (see _upkeep).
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

    @property
    def monitor_port(self) -> int:
        if self._monitor is None:
            raise RuntimeError("the host service has not started")
        return self._monitor.port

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
        # R3 D15: the monitor key is read with the link keys, before the store, so that a bad
        # key refuses the start before anything is served; the guard looks for its texts too.
        monitor_key = self._read_monitor_key()
        key_texts = (*key_texts, *monitor_key.texts)
        store = AuthorityStore.open(config.store_path, release=RELEASE)
        self._store = store
        verifier = DecisionVerifier(
            config.trusted_signers_path,
            config.ssh_keygen,
            skew=timedelta(seconds=config.clock_skew_seconds),
        )
        failures = self._verify_recorded(store, verifier)
        epoch = begin_epoch(store, utc_now())
        self._note_monitor_key(store, monitor_key, epoch.value, epoch.host_instance_id)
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
        # R3 sections 6.1 and 6.2: the launcher's terminals, seeded here from its hello (when
        # the link has one) before anything is served, so that the first request is checked
        # against them, then followed from its record, each page handed to the authority; and
        # the relay's terminals, read by a follower of their own. Both read on their threads
        # once the host is ready to serve.
        follower = TerminalFollower(launcher, authority.terminal_page)
        relay_follower = RelayTerminalFollower(relay)
        self._followers = [follower, relay_follower]
        if launcher.facts is not None:
            try:
                follower.poll()
            except Exception:  # its thread seeds again; the failure is logged
                self.log.exception("the launcher's terminals could not be seeded at start")
        offsets = TerminalOffsets()
        self._agent = AgentServer(
            (config.agent_host, config.agent_port),
            authority,
            log=self.log,
            max_request_bytes=config.max_request_bytes,
            socket_timeout_seconds=config.socket_timeout_seconds,
            max_waiters=config.event_bounds.max_waiters,
        )
        # R3 section 9: the command ledger settles what the previous epoch left before the
        # monitor serves, and takes the routes of the terminal commands and of the mode change
        # before it starts; the hub reads the store, the ledger and the sources.
        ledger = CommandLedger(store)
        settled = ledger.settle_at_start()
        routes = TerminalRoutes(
            store,
            launcher,
            relay,
            executor,
            lambda: follower.snapshot,
            lambda: relay_follower.snapshot,
        )
        for command, route in routes.routes().items():
            ledger.register(command, route)
        sources = _MonitorSources(
            authority,
            store,
            {"launcher": launcher, "executor": executor, "relay": relay},
            config,
            launcher_terminals=lambda: follower.snapshot,
            relay_terminals=lambda: relay_follower.snapshot,
            offsets=offsets,
        )
        hub = ChannelHub(store, ledger, sources, host_instance_id=epoch.host_instance_id)
        ledger.add_listener(hub.poke)
        self._ledger = ledger
        self._hub = hub
        # R3 D9: the operator socket serves the mode; R3 section 6.1: the monitor forwards
        # each terminal's reads to its owner.
        self._operator = OperatorServer(
            config.socket_path,
            authority,
            log=self.log,
            socket_timeout_seconds=config.socket_timeout_seconds,
            modes=ExecutionModes(store, ledger, lambda: follower.snapshot, hub.terminal),
        )
        self._monitor = MonitorServer(
            (config.monitor_host, config.monitor_port),
            key=monitor_key.key,
            hub=hub,
            ledger=ledger,
            hello=sources,
            host_instance_id=epoch.host_instance_id,
            started_at=epoch.started_at,
            log=self.log,
            max_request_bytes=config.max_request_bytes,
            socket_timeout_seconds=config.socket_timeout_seconds,
            terminal_reads=ForwardedTerminalReads(
                launcher,
                relay,
                lambda: follower.snapshot,
                lambda: relay_follower.snapshot,
                hub.terminal,
                offsets,
            ),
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
                    "monitor_address": f"{config.monitor_host}:{self._monitor.port}",
                    "integrity_failures": len(failures),
                    "monitor_commands_settled": settled,
                },
            )
        # The terminal followers read on their threads from now on; the hub computes every
        # section once, so that the first read finds the current state; the ledger starts a
        # sender per endpoint a registered kind is applied at.
        for reader in self._followers:
            reader.start()
        hub.start()
        ledger.start()
        for name, target in (
            ("orbital-host-agent", self._agent.serve_forever),
            ("orbital-host-operator", self._operator.serve_forever),
            ("orbital-host-monitor", self._monitor.serve_forever),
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
        self.log.info(
            "orbital-host monitor serving on %s:%d", config.monitor_host, self._monitor.port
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

    def _read_monitor_key(self) -> MonitorKeyFile:
        """The monitor key, created at the first start (R3 D15). Its texts join the link keys'
        for the credential guard."""
        path = self.config.monitor_key_path
        try:
            return load_monitor_key(path)
        except (OSError, ValueError) as exc:
            raise HostStartError(f"the monitor key cannot be read from {path}: {exc}") from None

    def _note_monitor_key(
        self, store: AuthorityStore, key: MonitorKeyFile, epoch: str, subject: str
    ) -> None:
        """Keep the monitor key's SHA-256 in the store. A start whose key is not the stored
        one, the first start's included, is recorded in the timeline, so that a replaced key
        file is noticed (R3 D15)."""
        previous = store.monitor_key_digest()
        if previous == key.sha256:
            return
        with store.transaction():
            store.set_monitor_key_digest(key.sha256)
            store.record(
                "monitor_key_changed",
                utc_now(),
                epoch=epoch,
                subject=subject,
                detail={"created": key.created, "previous_sha256": previous, "sha256": key.sha256},
            )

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
        # Each terminal follower ends once its read in flight is done, before the authority
        # and the store close.
        for reader in self._followers:
            reader.stop()
        # A waiting monitor read ends now, and a later one does not wait (R3 section 9).
        if self._hub is not None:
            self._hub.stop()
        for server in (self._agent, self._operator, self._monitor):
            if server is not None:
                server.shutdown()
        if self._monitor is not None:
            # A kept-alive monitor connection's thread waits for its next request; it ends once
            # its connection reads end of file.
            self._monitor.close_connections()
        if self._ledger is not None:
            # A row the senders leave unsettled is asked again after the next start.
            self._ledger.stop()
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
        # The terminal followers, the hub and the ledger stop before the store closes; a second
        # stop does nothing.
        for reader in self._followers:
            reader.stop()
        if self._hub is not None:
            self._hub.stop()
        if self._ledger is not None:
            self._ledger.stop()
        for server in (self._agent, self._operator, self._monitor):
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
        """One round: each link's hello (when it has none, or its component may have
        restarted) and its lease; then the attestation consumptions the relay has not
        acknowledged, and, when the launcher link (re)connected, the open engagement's worker
        skill (R2 section 7.2).

        A component that restarted refuses the lease that names its earlier epoch, and the
        link is reported down. Such a link says hello before its next lease even if it is up
        by then: every answer keeps a link up, and the terminal followers read each second
        (R3 section 6.1), so without the hello each lease would name the earlier epoch again."""
        authority = self._authority
        if authority is None:
            return
        epoch = authority.epoch
        launcher_connected = False
        for link in self._links:
            try:
                connecting = link.facts is None or not link.up or link.name in self._reported_down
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
            # R3 section 6.2: the executor's process dispatches whose terminals ended, and those
            # a seed of the launcher's terminals found open, are closed.
            try:
                authority.close_processes()
            except Exception:  # the sweep keeps running; each failure is logged
                self.log.exception("the closing of the executor's process dispatches failed")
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
