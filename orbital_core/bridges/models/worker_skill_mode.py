"""The worker skill's mode on a task and the launcher's install scope (R2 sections 6.5, 7.1,
7.5; D3, D4)."""

from __future__ import annotations

from enum import StrEnum


class WorkerSkillMode(StrEnum):
    """How the worker skill reaches a task's Claude session.

    * ``loaded``: the launcher passes the engagement plugin, or the installation you enrolled,
      with ``--plugin-dir``; the default.
    * ``quoted``: degraded; the brief itself quotes the worker instructions (``delegate
      --worker-skill quoted``). Recorded on the task and never a pass.
    * ``disabled``: no worker skill reaches the session: the launcher's scope is ``off``, or
      nothing is enrolled under ``external``.
    """

    LOADED = "loaded"
    QUOTED = "quoted"
    DISABLED = "disabled"


class WorkerSkillScope(StrEnum):
    """``ORBITAL_WORKER_SKILL_SCOPE``: where the launcher's worker skill comes from.

    * ``engagement``: the launcher writes a plugin per engagement in the launch sandbox from
      its own release copy; the default.
    * ``external``: an installation you enrolled (``orbital-control skills enroll PATH``),
      which the launcher hashes the same way.
    * ``off``: no worker skill.
    """

    ENGAGEMENT = "engagement"
    EXTERNAL = "external"
    OFF = "off"
