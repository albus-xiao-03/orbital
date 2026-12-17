"""The bridges between Codex and Claude Code (requirements R1, R1a and R2).

On the Codex side, tasks go to the selected Claude Code conversation through the host service
and their records are read back (``/v2/``, :class:`SessionClient`); R1's client
(:class:`BridgeClient`, ``/v1/``) still submits on a compatibility engagement. R2 adds a task's
events (:class:`TaskEvent`, read in pages, :class:`EventPage`: the worker's milestones,
blockers, questions and hand-off, and the host's lifecycle events), replies to the worker's
questions with their receipts (:class:`ReplyReceipt` and its levels, :class:`ReceiptLevel`),
and the capsule a task's record carries (:class:`TaskRecord`: the execution mode, the
executor's report, the worker's claims and objective statement, the termination state). A host
service names what it offers in :class:`Capabilities`. On the worker side, ``orbital-bridge
serve`` (:class:`BridgeServer`) is the executor of the commands Claude Code's tools issue, and
``orbital-report`` is the worker's helper; the launcher runs Claude Code itself, in the launch
sandbox.

Codex side, reading a task delegated with ``orbital-bridge delegate``::

    from orbital_core.bridges import ClientConfig, SessionClient

    client = SessionClient(ClientConfig.from_session_env())
    outcome = client.task(task_id, max_wait_seconds=600)

Following its events until one asks for action (a question, a blocker, the settlement), then
waiting until the worker has acknowledged a reply sent with ``orbital-bridge reply``::

    from orbital_core.bridges import ReceiptLevel

    followed = client.follow_events(task_id, lambda page: print(page.events))
    waited = client.wait_receipt(task_id, reply_id, ReceiptLevel.ACKNOWLEDGED)

R1's client, on a compatibility engagement::

    from orbital_core.bridges import BridgeClient, ClientConfig, TaskStatus

    client = BridgeClient(ClientConfig.from_env())
    result = client.run("Reply with exactly: ORBITAL-OK")
    if result.status is TaskStatus.SUCCEEDED:
        print(result.response)  # Claude Code's own report; judge it yourself

The command line ``orbital-bridge`` (or ``python -m orbital_core.bridges``) offers
``delegate``, ``task``, ``events``, ``reply``, ``receipt``, ``selection``, ``propose``,
``retries`` and ``skills`` on the Codex side, each printing NDJSON; R1's ``submit``, ``wait``
and ``ping``; and ``serve``, the executor, on the worker side.
"""

from orbital_core.bridges.auth.shared_key import SharedKey
from orbital_core.bridges.client.bridge_client import BridgeClient
from orbital_core.bridges.client.client_config import ClientConfig
from orbital_core.bridges.client.session_client import EventFollow, ReceiptWait, SessionClient
from orbital_core.bridges.client.utils.session_client import ReplyOutcome, TaskOutcome
from orbital_core.bridges.executor.claude_code_executor import ClaudeCodeExecutor
from orbital_core.bridges.models.capabilities import Capabilities
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.error_detail import ErrorDetail
from orbital_core.bridges.models.event_class import EventClass
from orbital_core.bridges.models.event_kind import EventKind
from orbital_core.bridges.models.event_origin import EventOrigin
from orbital_core.bridges.models.event_page import EventPage
from orbital_core.bridges.models.execution_mode import ExecutionMode
from orbital_core.bridges.models.executor_report import ExecutorReport
from orbital_core.bridges.models.objective_statement import ObjectiveStatement
from orbital_core.bridges.models.receipt_level import ReceiptLevel
from orbital_core.bridges.models.reply_receipt import ReplyReceipt, ReplyRequest
from orbital_core.bridges.models.task_event import TaskEvent
from orbital_core.bridges.models.task_record import ReportsState, TaskRecord
from orbital_core.bridges.models.task_request import TaskRequest
from orbital_core.bridges.models.task_result import TaskResult
from orbital_core.bridges.models.task_status import TaskStatus
from orbital_core.bridges.models.termination_state import TerminationState
from orbital_core.bridges.models.worker_claims import WorkerClaims
from orbital_core.bridges.models.worker_skill_mode import WorkerSkillMode
from orbital_core.bridges.server.bridge_server import BridgeServer
from orbital_core.bridges.server.server_config import ServerConfig

__all__ = [
    "BridgeClient",
    "BridgeServer",
    "Capabilities",
    "ClaudeCodeExecutor",
    "ClientConfig",
    "ErrorCode",
    "ErrorDetail",
    "EventClass",
    "EventFollow",
    "EventKind",
    "EventOrigin",
    "EventPage",
    "ExecutionMode",
    "ExecutorReport",
    "ObjectiveStatement",
    "ReceiptLevel",
    "ReceiptWait",
    "ReplyOutcome",
    "ReplyReceipt",
    "ReplyRequest",
    "ReportsState",
    "ServerConfig",
    "SessionClient",
    "SharedKey",
    "TaskEvent",
    "TaskOutcome",
    "TaskRecord",
    "TaskRequest",
    "TaskResult",
    "TaskStatus",
    "TerminationState",
    "WorkerClaims",
    "WorkerSkillMode",
]
