"""The executor's reads of its interactive processes' dispatches for the host (plan R3 6.2):
``GET /x1/processes`` and ``GET /x1/processes/<dispatch_id>``, which the request handler serves
under the executor key beside ``/x1/state``.

An interactive Claude Code process has one executor dispatch: ``open_process`` opens it,
``close_process`` closes it, and an executor restart leaves it lost, its worker credential
having died with the executor process that held it. Each read answers with the executor's
record of the dispatch (``ExecutorProcess``: the dispatch, its session, its state and its
times), never a token or a digest:

- ``GET /x1/processes`` (:meth:`ProcessReads.processes_document`): ``{"boot_ns",
  "processes"}``, the dispatches not closed (open or lost), most recently changed first, at
  most :data:`MAX_PROCESSES`. The host reads it at its start and closes each one that is not
  its live terminal's. A closed dispatch leaves the list, so a host that reads it again after
  closing reaches any beyond the first :data:`MAX_PROCESSES`.
- ``GET /x1/processes/<dispatch_id>`` (:meth:`ProcessReads.process_document`):
  ``{"boot_ns", "process"}``, the record whatever its state, ``null`` when the executor holds
  no process dispatch by that id (a ``404`` would be ambiguous with an executor without the
  route, as for ``/x1/reservations/<reservation_id>``).

A task's dispatch is never answered here: the registry's process accessors read process
dispatches only. A failed read of the record raises ``ExecutorStoreError``, which the request
handler answers ``503 storage_unavailable``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from orbital_core.bridges.server.task_registry import (
    PROCESS_LOST,
    PROCESS_OPEN,
    TaskRegistry,
    process_record,
)

MAX_PROCESSES = 100
"""The most process dispatches ``GET /x1/processes`` lists."""

LISTED_STATES = (PROCESS_OPEN, PROCESS_LOST)
"""The stored states ``GET /x1/processes`` lists: every process dispatch not closed."""


class ProcessReads:
    """The two reads over *registry*. *boot* is the executor's boot clock (nanoseconds): each
    answer's ``boot_ns``, taken once the record has been read."""

    def __init__(self, registry: TaskRegistry, *, boot: Callable[[], int]) -> None:
        self._registry = registry
        self._boot = boot

    def processes_document(self) -> dict[str, Any]:
        """``GET /x1/processes``: the process dispatches not closed, most recently changed
        first, at most :data:`MAX_PROCESSES`."""
        rows = self._registry.process_dispatches(states=LISTED_STATES, limit=MAX_PROCESSES)
        processes = [process_record(row).to_dict() for row in rows]
        return {"boot_ns": self._boot(), "processes": processes}

    def process_document(self, dispatch_id: str) -> dict[str, Any]:
        """``GET /x1/processes/<dispatch_id>``: the record of that process dispatch, ``null``
        when there is none."""
        row = self._registry.process_dispatch(dispatch_id)
        process = None if row is None else process_record(row).to_dict()
        return {"boot_ns": self._boot(), "process": process}
