"""The bridges between Codex and Claude Code (requirements R1 and R1a).

On the Codex side, tasks go to the selected Claude Code conversation through the host service
and their records are read back (``/v2/``, :class:`SessionClient`); R1's client
(:class:`BridgeClient`, ``/v1/``) still submits on a compatibility engagement. On the worker
side, ``orbital-bridge serve`` (:class:`BridgeServer`) is the executor of the commands Claude
Code's tools issue; the launcher runs Claude Code itself, in the launch sandbox.

Codex side, reading a task delegated with ``orbital-bridge delegate``::

    from orbital_core.bridges import ClientConfig, SessionClient

    client = SessionClient(ClientConfig.from_env())
    outcome = client.task(task_id, max_wait_seconds=600)

R1's client, on a compatibility engagement::

    from orbital_core.bridges import BridgeClient, ClientConfig, TaskStatus

    client = BridgeClient(ClientConfig.from_env())
    result = client.run("Reply with exactly: ORBITAL-OK")
    if result.status is TaskStatus.SUCCEEDED:
        print(result.response)  # Claude Code's own report; judge it yourself

The command line ``orbital-bridge`` (or ``python -m orbital_core.bridges``) offers
``delegate``, ``task``, ``selection`` and ``propose`` on the Codex side, R1's ``submit``,
``wait`` and ``ping``, and ``serve``, the executor, on the worker side.
"""

from orbital_core.bridges.auth.shared_key import SharedKey
from orbital_core.bridges.client.bridge_client import BridgeClient
from orbital_core.bridges.client.client_config import ClientConfig
from orbital_core.bridges.client.session_client import SessionClient
from orbital_core.bridges.client.utils.session_client import TaskOutcome
from orbital_core.bridges.executor.claude_code_executor import ClaudeCodeExecutor
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.error_detail import ErrorDetail
from orbital_core.bridges.models.task_request import TaskRequest
from orbital_core.bridges.models.task_result import TaskResult
from orbital_core.bridges.models.task_status import TaskStatus
from orbital_core.bridges.server.bridge_server import BridgeServer
from orbital_core.bridges.server.server_config import ServerConfig

__all__ = [
    "BridgeClient",
    "BridgeServer",
    "ClaudeCodeExecutor",
    "ClientConfig",
    "ErrorCode",
    "ErrorDetail",
    "ServerConfig",
    "SessionClient",
    "SharedKey",
    "TaskOutcome",
    "TaskRequest",
    "TaskResult",
    "TaskStatus",
]
