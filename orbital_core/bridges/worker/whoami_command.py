"""``orbital-report whoami`` (R2 sections 7.3, 7.4): the capability's task, session, selection
revision, deadline, time left and window, as the executor sees them. Diagnostic: in
headless runs the task id comes from ``ORBITAL_TASK_ID``."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TextIO

from orbital_core.bridges.models.task_event import WORKER_WHOAMI_PATH
from orbital_core.bridges.worker.utils import EXIT_REFUSED, EXIT_STORED, EXIT_UNCONFIRMED, emit
from orbital_core.bridges.worker.worker_client import TransportError, WorkerClient
from orbital_core.bridges.worker.worker_config import WorkerConfig


def run(env: Mapping[str, str], stream: TextIO | None = None) -> int:
    config = WorkerConfig.from_env(env)
    if config is None:
        emit(
            {
                "unconfirmed": "no_capability",
                "message": "this command carries no worker capability: the task does not report",
            },
            stream,
        )
        return EXIT_UNCONFIRMED
    try:
        reply = WorkerClient(config.socket_path, config.token).get(WORKER_WHOAMI_PATH)
    except TransportError as exc:
        emit({"unconfirmed": exc.reason, "message": str(exc)}, stream)
        return EXIT_UNCONFIRMED
    if reply.status == 200:
        emit(reply.document, stream)
        return EXIT_STORED
    error = reply.error()
    if error is not None and 400 <= reply.status < 500:
        emit({"refused": error[0], "message": error[1]}, stream)
        return EXIT_REFUSED
    reason = error[0] if error is not None and reply.status >= 500 else "response_malformed"
    message = error[1] if error is not None else f"an unexpected answer (HTTP {reply.status})"
    emit({"unconfirmed": reason, "message": message}, stream)
    return EXIT_UNCONFIRMED
