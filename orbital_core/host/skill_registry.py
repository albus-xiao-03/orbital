"""The host service's skill registrations (R2 sections 7.1 and 8.1), in ``skill_installations``.

Two kinds of registration:

* The engagement's **worker skill** (``orbital-worker``), from the launcher's answer to
  ``register_engagement`` (the engagement plugin it wrote from its release copy) or
  ``enroll_skill`` (an external installation you enrol, which it hashed). The launcher computed
  the per-file entries outside the agents' reach, so they are taken as given. Every document
  that creates or selects a session lists them in ``context.skills``, and the launcher compares
  the plugin with them before each launch. One is active per engagement: an answer naming other
  entries replaces it, and an answer naming none (scope ``external`` with nothing enrolled, or
  ``off``) ends it.
* **Codex installations** (``orbital-coordinator``), registered by ``orbital-bridge skills
  install``. This host renders its own package copy with the submitted install id; the
  submitted entries must equal that rendering, which is what the registration keeps and what
  ``skills check`` compares a copy with. A registration is evidence, not authority: it acts for
  no thread and changes no task, session or selection. Replacing another engagement's
  registration of the same path needs ``replace`` (``skill_installation_conflict``).

The store keeps one active worker registration per engagement, one active path per agent and
one active install id per engagement. Each registration is recorded in the timeline
(``skill_registered``, ``skill_unregistered``), with the registrations it replaced. This module
holds the rules only: the caller holds the authority's lock and talks to the launcher.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from orbital_core.bridges.installation.skill_installer import (
    SkillSource,
    expected_files,
    load_source,
)
from orbital_core.bridges.installation.utils import InstallationError
from orbital_core.bridges.models.decision_context import SkillEntry, SkillFile
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.skill_installation import (
    COORDINATOR_SKILL,
    InstallationState,
    SkillAgent,
    SkillInstallation,
    SkillSubmission,
    WorkerPlugin,
    WorkerSkillAnswer,
)
from orbital_core.bridges.models.utils import new_id
from orbital_core.bridges.models.worker_skill_mode import WorkerSkillScope
from orbital_core.host.authority_store import AuthorityStore
from orbital_core.host.utils import AuthorityError

# The newest registrations a listing returns.
MAX_LISTED = 100
# How a worker registration came about (the timeline's ``via``).
VIA_INSTALL = "install"
VIA_REGISTER = "register_engagement"
VIA_ENROLL = "enroll_skill"


class SkillRegistry:
    """The rules over ``skill_installations``; *source* gives this host's own package copy of
    the coordinator skill (its sources as packaged, by default)."""

    def __init__(
        self, store: AuthorityStore, *, source: Callable[[], SkillSource] | None = None
    ) -> None:
        self._store = store
        self._load = source or (lambda: load_source(COORDINATOR_SKILL))
        self._source: SkillSource | None = None

    # --- reads -------------------------------------------------------------------------------

    def coordinator_source(self) -> SkillSource:
        """This host's package copy of ``orbital-coordinator``, read once."""
        if self._source is None:
            try:
                self._source = self._load()
            except InstallationError as exc:
                raise AuthorityError(
                    ErrorCode.INVALID_REQUEST,
                    f"This host service's own copy of {COORDINATOR_SKILL} cannot be read "
                    f"({exc.message}); no Codex installation can be registered.",
                ) from None
        return self._source

    def worker(self, engagement_id: str) -> SkillInstallation | None:
        """*engagement_id*'s active worker skill registration."""
        return self._store.active_worker_installation(engagement_id)

    def document_skills(
        self, engagement_id: str, scope: WorkerSkillScope | None
    ) -> tuple[SkillEntry, ...]:
        """What a document creating or selecting a session in *engagement_id* lists in
        ``context.skills`` by default: its registered worker skill, unless the launcher loads
        none (*scope* ``off``, or ``None`` for a launcher without worker skills)."""
        if scope is None or scope is WorkerSkillScope.OFF:
            return ()
        found = self.worker(engagement_id)
        return () if found is None else (found.entry(),)

    def listing(self, engagement_id: str | None, scope: WorkerSkillScope | None) -> dict[str, Any]:
        """``GET /v2/skills/installations``: the engagement's registrations, newest
        :data:`MAX_LISTED`, oldest first, the active worker skill's included, with the
        launcher's scope (``None`` when the launcher has said none)."""
        found = [] if engagement_id is None else self._store.skill_installations(engagement_id)
        return {
            "engagement_id": engagement_id,
            "launcher_scope": None if scope is None else scope.value,
            "installations": [item.to_dict() for item in found[-MAX_LISTED:]],
        }

    # --- Codex installations -----------------------------------------------------------------

    def register_codex(
        self, engagement_id: str, submission: SkillSubmission, now: datetime, *, epoch: str
    ) -> tuple[SkillInstallation, bool]:
        """Register *submission* for *engagement_id*: the registration and whether it is new
        (``False``: an identical one was active, nothing changed)."""
        source = self.coordinator_source()
        if submission.revision != source.revision:
            raise AuthorityError(
                ErrorCode.INVALID_REQUEST,
                f"The installation's revision is {submission.revision}; this host service's "
                f"package gives {source.revision}. Install the skill from the same ORBITAL "
                "release as the host service.",
            )
        expected = expected_files(SkillAgent.CODEX, submission.install_id, source=source)
        if submission.files != expected:
            differing = _differing_paths(submission.files, expected)
            raise AuthorityError(
                ErrorCode.INVALID_REQUEST,
                "The installation's per-file entries are not this host service's rendering of "
                "its own package copy with that install id (" + ", ".join(differing) + ").",
            )
        at_path = self._store.active_installation_at(SkillAgent.CODEX, submission.path)
        if (
            at_path is not None
            and at_path.engagement_id == engagement_id
            and at_path.install_id == submission.install_id
            and at_path.revision == submission.revision
            and at_path.scope is submission.scope
        ):
            return at_path, False
        if (
            at_path is not None
            and at_path.engagement_id != engagement_id
            and not submission.replace
        ):
            raise AuthorityError(
                ErrorCode.SKILL_INSTALLATION_CONFLICT,
                f"{submission.path} is registered for engagement {at_path.engagement_id}; "
                "--replace replaces that registration.",
            )
        same_id = self._store.active_installation_of(engagement_id, submission.install_id)
        if same_id is not None and same_id.agent is not SkillAgent.CODEX:
            raise AuthorityError(
                ErrorCode.SKILL_INSTALLATION_CONFLICT,
                f"Install id {submission.install_id} is the engagement's worker skill's.",
            )
        installation = SkillInstallation(
            registration_id=new_id(),
            engagement_id=engagement_id,
            agent=SkillAgent.CODEX,
            skill=COORDINATOR_SKILL,
            revision=submission.revision,
            install_id=submission.install_id,
            scope=submission.scope,
            path=submission.path,
            files=expected,
            invocation=None,
            state=InstallationState.ACTIVE,
            registered_at=now,
        )
        self._commit(installation, [at_path, same_id], now, epoch=epoch, via=VIA_INSTALL)
        return installation, True

    # --- the worker skill --------------------------------------------------------------------

    def register_worker(
        self, answer: WorkerSkillAnswer, now: datetime, *, epoch: str, via: str
    ) -> tuple[SkillInstallation | None, bool]:
        """Take the launcher's *answer* for its engagement: the active worker registration
        afterwards and whether this changed it."""
        engagement_id = answer.engagement_id
        current = self.worker(engagement_id)
        plugin = answer.plugin
        if plugin is None:
            if current is None:
                return None, False
            with self._store.transaction():
                self._store.put_skill_installation(current.replaced(now, None))
                self._store.record(
                    "skill_unregistered",
                    now,
                    epoch=epoch,
                    subject=current.registration_id,
                    detail={
                        "engagement_id": engagement_id,
                        "agent": current.agent.value,
                        "install_id": current.install_id,
                        "launcher_scope": answer.scope.value,
                        "via": via,
                    },
                )
            return None, True
        if current is not None and _same_worker(current, plugin):
            return current, False
        installation = SkillInstallation(
            registration_id=new_id(),
            engagement_id=engagement_id,
            agent=SkillAgent.CLAUDE,
            skill=plugin.skill,
            revision=plugin.revision,
            install_id=plugin.install_id,
            scope=plugin.scope,
            path=plugin.plugin_dir,
            files=plugin.files,
            invocation=plugin.invocation,
            state=InstallationState.ACTIVE,
            registered_at=now,
        )
        # An external installation keeps its path and install id across engagements: an
        # earlier engagement's registration of that path gives way, as the store keeps one
        # active path per agent.
        at_path = self._store.active_installation_at(SkillAgent.CLAUDE, plugin.plugin_dir)
        same_id = self._store.active_installation_of(engagement_id, plugin.install_id)
        self._commit(installation, [current, at_path, same_id], now, epoch=epoch, via=via)
        return installation, True

    # --- shared ------------------------------------------------------------------------------

    def _commit(
        self,
        installation: SkillInstallation,
        earlier: list[SkillInstallation | None],
        now: datetime,
        *,
        epoch: str,
        via: str,
    ) -> None:
        """Record *installation*, every distinct active registration in *earlier* replaced by
        it, and the timeline entry, in one transaction."""
        replaced: dict[str, SkillInstallation] = {}
        for item in earlier:
            if item is not None and item.is_active:
                replaced[item.registration_id] = item
        with self._store.transaction():
            for item in replaced.values():
                self._store.put_skill_installation(item.replaced(now, installation.registration_id))
            self._store.put_skill_installation(installation)
            self._store.record(
                "skill_registered",
                now,
                epoch=epoch,
                subject=installation.registration_id,
                detail={
                    "engagement_id": installation.engagement_id,
                    "agent": installation.agent.value,
                    "skill": installation.skill,
                    "revision": installation.revision,
                    "install_id": installation.install_id,
                    "scope": installation.scope.value,
                    "path": installation.path,
                    "files": len(installation.files),
                    "via": via,
                    "replaced": sorted(replaced),
                },
            )


def _same_worker(current: SkillInstallation, plugin: WorkerPlugin) -> bool:
    """Whether *plugin* is what *current* registered: entries, directory, scope, invocation."""
    return (
        current.matches(plugin.entry())
        and current.path == plugin.plugin_dir
        and current.scope is plugin.scope
        and current.invocation == plugin.invocation
    )


def _differing_paths(found: tuple[SkillFile, ...], expected: tuple[SkillFile, ...]) -> list[str]:
    """The paths whose entry is missing, extra or different between the two lists."""
    first = {item.path: item for item in found}
    second = {item.path: item for item in expected}
    return sorted(path for path in set(first) | set(second) if first.get(path) != second.get(path))
