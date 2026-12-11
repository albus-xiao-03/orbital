"""``orbital-bridge skills install|status|check`` (plan R2 sections 6.8, 7.4 and 8.1; D1, D4; F-5).

* ``install --agent codex [--scope engagement|repository|user] [--target DIR] [--replace]``
  writes ``orbital-coordinator`` for the open engagement (``GET /v2/selection``) and registers
  it with the host service, whose own package copy gives the expected per-file entries. The
  root is ``~/.local/share/orbital/skills/<engagement>/`` (``engagement``, the default), the
  ``.agents/skills/`` of the working directory's repository (``repository``) or
  ``$CODEX_HOME/skills/`` (``user``; ``~/.codex`` by default); ``--target DIR`` replaces it.
  A directory there holding another engagement's installation, or no ORBITAL installation, is
  refused (``skill_installation_conflict``) unless ``--replace``; one of the same engagement
  and revision keeps its install id and is rewritten only if its files differ. Codex 0.172.0
  has no configuration override that adds a skill root (F-5), so a Codex CLI session does not
  load a copy at engagement scope; the command says so.
* ``install --agent claude --target DIR [--replace]`` writes the worker plugin as
  ``DIR/orbital/`` for enrolment (``orbital-control skills enroll``) and registers nothing: the
  launcher hashes an installation when you enrol it, and otherwise writes its own plugin.
* ``status [--agent codex|claude]`` prints one line per copy found: the Codex roots the
  scanner reads, the engagement roots and the paths the host has registered, with whether the
  host registered each copy's install id and whether its files match that registration; the
  workspace's ``.claude/skills/`` copies of the worker skill, which the launcher refuses before
  release. Which copy a loader prefers is unknown (F-5): ``order`` is ``unknown``. Without the
  coordinator credential the host is not read.
* ``check --skill orbital-coordinator --revision REV --install-id ID`` compares the copy that
  carries ID with the host's registration of ID, file by file over the exact set, and lists
  every other same-named copy a Codex session could load as a shadow: ``match``, ``mismatch``
  or ``shadowed``. It runs in the Codex sandbox, so it is advisory (K14). The worker skill is
  checked by the launcher before every launch, not here.

Output is NDJSON on stdout, one object per line with its ``type``. Exit codes: 0 ok or
``match``; 1 ``mismatch`` or ``shadowed`` (``check``, whose last line names its
``result``), ``skill_installation_conflict`` or a failed write (``install``); 2 usage;
4 communication error; 5 refused.
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from orbital_core.bridges.cli.utils import (
    EXIT_FAILED,
    EXIT_SUCCEEDED,
    add_client_options,
    build_session_client,
    exit_code_for,
    print_json,
    usage_error,
)
from orbital_core.bridges.client.session_client import SessionClient
from orbital_core.bridges.installation.skill_installer import (
    InstallOutcome,
    compare_installation,
    install,
)
from orbital_core.bridges.installation.skill_scanner import (
    CopyLocation,
    FoundCopy,
    ScanResult,
    SkillRoot,
    claude_roots,
    codex_roots,
    engagement_root,
    engagement_roots,
    find_copies,
    read_copy,
    repository_root,
)
from orbital_core.bridges.installation.utils import InstallationError
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.error_detail import ErrorDetail
from orbital_core.bridges.models.skill_installation import (
    COORDINATOR_SKILL,
    WORKER_SKILL,
    SkillAgent,
    SkillInstallation,
    SkillScope,
    SkillSubmission,
    revision_skill,
)
from orbital_core.bridges.models.utils import is_uuid

CODEX_SCOPES = (SkillScope.ENGAGEMENT, SkillScope.REPOSITORY, SkillScope.USER)
ORDER_UNKNOWN = "unknown"
MATCH = "match"
MISMATCH = "mismatch"
SHADOWED = "shadowed"
REPOSITORY_WARNING = (
    "repository-scope files are untracked in your workspace; whether to commit or ignore them "
    "is yours"
)
ENGAGEMENT_NOTICE = (
    "Codex 0.172.0 has no configuration override that adds a skill root, so a Codex CLI "
    "session does not load this copy; --scope repository or --scope user writes one it loads, "
    "and from R3 the relay loads this one (skills/extraRoots/set)"
)
CLAUDE_NOTICE = (
    "enrol it with: orbital-control skills enroll {path} (the launcher runs with "
    "ORBITAL_WORKER_SKILL_SCOPE=external and must reach the path; the run user must be "
    "unable to change it)"
)


class SkillsCommand:
    """Install, list and check the ORBITAL skills."""

    def configure(self, commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
        parser = commands.add_parser(
            "skills",
            allow_abbrev=False,
            help="install, list and check the ORBITAL skills",
            description=(
                "Install the coordinator skill for the engagement, list every copy found, and "
                "check the copy a session loaded against the host's registration. NDJSON "
                "output."
            ),
        )
        actions = parser.add_subparsers(dest="action", metavar="ACTION", required=True)
        installing = actions.add_parser(
            "install",
            allow_abbrev=False,
            help="install a skill (Codex: for the open engagement, registered with the host)",
        )
        installing.add_argument(
            "--agent", required=True, choices=[agent.value for agent in SkillAgent]
        )
        installing.add_argument(
            "--scope",
            choices=[scope.value for scope in CODEX_SCOPES],
            help="Codex only: engagement (default), repository or user",
        )
        installing.add_argument(
            "--target", metavar="DIR", help="the root to write into instead of the scope's"
        )
        installing.add_argument(
            "--replace",
            action="store_true",
            help="overwrite another engagement's installation, or a directory holding none",
        )
        add_client_options(installing)
        installing.set_defaults(handler=self.run_install)
        status = actions.add_parser(
            "status", allow_abbrev=False, help="list every copy found, with its scope"
        )
        status.add_argument("--agent", choices=[agent.value for agent in SkillAgent])
        add_client_options(status)
        status.set_defaults(handler=self.run_status)
        check = actions.add_parser(
            "check",
            allow_abbrev=False,
            help="compare the copy carrying an install id with the host's registration",
        )
        check.add_argument("--skill", required=True, metavar="NAME")
        check.add_argument("--revision", required=True, metavar="REV")
        check.add_argument("--install-id", required=True, metavar="ID")
        add_client_options(check)
        check.set_defaults(handler=self.run_check)

    # --- install ---------------------------------------------------------------------------------

    def run_install(self, args: argparse.Namespace) -> int:
        agent = SkillAgent(args.agent)
        if agent is SkillAgent.CLAUDE:
            return self._install_worker(args)
        scope = SkillScope(args.scope or SkillScope.ENGAGEMENT.value)
        if (
            scope is SkillScope.REPOSITORY
            and args.target is None
            and repository_root(Path.cwd()) is None
        ):
            return usage_error(
                "--scope repository needs a working directory inside a git repository "
                "(or --target DIR)"
            )
        try:
            client = build_session_client(args, os.environ)
        except ValueError as exc:
            return usage_error(str(exc))
        snapshot = client.selection()
        if isinstance(snapshot, ErrorDetail):
            return _failed(snapshot)
        engagement = snapshot.get("engagement")
        engagement_id = engagement.get("engagement_id") if isinstance(engagement, dict) else None
        if not is_uuid(engagement_id):
            return _failed(
                ErrorDetail(
                    ErrorCode.NO_ENGAGEMENT, "No engagement is open; nothing was installed."
                )
            )
        eid = str(engagement_id)
        try:
            root = _codex_root(scope, eid, args.target)
            outcome = install(
                SkillAgent.CODEX, root, engagement_id=eid, scope=scope, replace=args.replace
            )
        except InstallationError as exc:
            return _installation_failed(exc)
        print_json(_installed(outcome, SkillAgent.CODEX))
        if scope is SkillScope.REPOSITORY:
            print_json({"type": "warning", "message": REPOSITORY_WARNING})
        if scope is SkillScope.ENGAGEMENT:
            print_json({"type": "notice", "message": ENGAGEMENT_NOTICE})
        manifest = outcome.installation.manifest
        submission = SkillSubmission(
            agent=SkillAgent.CODEX,
            skill=manifest.skill,
            revision=manifest.revision,
            install_id=manifest.install_id,
            scope=scope,
            path=str(outcome.path),
            files=manifest.files,
            replace=args.replace,
        )
        answer = client.register_skill(submission.to_dict())
        if isinstance(answer, ErrorDetail):
            return _failed(answer, written=str(outcome.path))
        document, created = answer
        installation = document.get("installation")
        registration = installation if isinstance(installation, dict) else {}
        print_json(
            {
                "type": "registered",
                "engagement_id": document.get("engagement_id"),
                "registration_id": registration.get("registration_id"),
                "install_id": manifest.install_id,
                "created": created,
            }
        )
        return EXIT_SUCCEEDED

    def _install_worker(self, args: argparse.Namespace) -> int:
        if args.target is None:
            return usage_error(
                "the worker skill is the launcher's: --agent claude needs --target DIR, which "
                "writes an installation for orbital-control skills enroll"
            )
        if args.scope is not None:
            return usage_error(
                "--scope applies to --agent codex; the worker plugin is written for enrolment"
            )
        try:
            outcome = install(
                SkillAgent.CLAUDE,
                _absolute(args.target),
                engagement_id=None,
                scope=SkillScope.EXTERNAL,
                replace=args.replace,
            )
        except InstallationError as exc:
            return _installation_failed(exc)
        print_json(_installed(outcome, SkillAgent.CLAUDE))
        print_json({"type": "notice", "message": CLAUDE_NOTICE.format(path=outcome.path)})
        return EXIT_SUCCEEDED

    # --- status ----------------------------------------------------------------------------------

    def run_status(self, args: argparse.Namespace) -> int:
        agents = [SkillAgent(args.agent)] if args.agent else [SkillAgent.CODEX, SkillAgent.CLAUDE]
        cwd = Path.cwd()
        problems: list[str] = []
        lines: list[dict[str, Any]] = []
        host: dict[str, Any] = {"read": False, "reason": None}
        failure: ErrorDetail | None = None
        if SkillAgent.CODEX in agents:
            registrations: list[SkillInstallation] | None = None
            try:
                client = build_session_client(args, os.environ)
            except ValueError as exc:
                host["reason"] = f"not configured: {exc}"
            else:
                found = _registrations(client)
                if isinstance(found, ErrorDetail):
                    failure = found
                    host["reason"] = found.message
                else:
                    registrations = found[1]
                    host = {"read": True, "reason": None, "engagement_id": found[0]}
            scan = _codex_scan(cwd, registrations or [])
            problems.extend(scan.problems)
            lines.extend(_codex_line(copy, registrations) for copy in scan.copies)
        if SkillAgent.CLAUDE in agents:
            workspace = repository_root(cwd) or cwd
            scan = ScanResult()
            roots = claude_roots(workspace, scan)
            found_copies = find_copies(roots, WORKER_SKILL)
            problems.extend(scan.problems)
            problems.extend(found_copies.problems)
            lines.extend(_claude_line(copy) for copy in found_copies.copies)
        for line in lines:
            print_json(line)
        print_json(
            {
                "type": "summary",
                "copies": len(lines),
                "codex": sum(1 for line in lines if line["agent"] == SkillAgent.CODEX.value),
                "claude": sum(1 for line in lines if line["agent"] == SkillAgent.CLAUDE.value),
                "registered": sum(1 for line in lines if line["registered"] is True),
                "order": ORDER_UNKNOWN,
                "host": host,
                "problems": problems,
            }
        )
        if failure is not None:
            return exit_code_for(failure.code.category)
        return EXIT_SUCCEEDED

    # --- check -----------------------------------------------------------------------------------

    def run_check(self, args: argparse.Namespace) -> int:
        skill, revision, install_id = args.skill, args.revision, args.install_id
        if skill == WORKER_SKILL:
            return usage_error(
                "the worker skill is checked by the launcher before every launch; check "
                f"--skill {COORDINATOR_SKILL} here"
            )
        if skill != COORDINATOR_SKILL:
            return usage_error(f"--skill must be {COORDINATOR_SKILL}, not {skill!r}")
        if revision_skill(revision) != skill:
            return usage_error(f"--revision must be a revision of {skill}, not {revision!r}")
        if not is_uuid(install_id):
            return usage_error("--install-id must be a canonical, lowercase UUID")
        try:
            client = build_session_client(args, os.environ)
        except ValueError as exc:
            return usage_error(str(exc))
        found = _registrations(client)
        if isinstance(found, ErrorDetail):
            # Exit 1 is the check's own result (mismatch or shadowed), which its last line
            # names; a failed read exits with its category's code, whatever the code.
            _print_error(found)
            return exit_code_for(found.code.category)
        engagement_id, registrations = found
        problems: list[str] = []
        registration = _registration_of(registrations, install_id, problems)
        if registration is not None:
            if registration.skill != skill:
                problems.append(f"the registration of {install_id} is of {registration.skill}")
            if registration.revision != revision:
                problems.append(
                    f"the registration of {install_id} is revision {registration.revision}, "
                    f"not {revision}"
                )
        scan = _codex_scan(Path.cwd(), [] if registration is None else [registration])
        checked = _checked_copy(scan.copies, install_id, registration)
        if checked is None:
            problems.append(f"no copy of {skill} on disk carries the install id {install_id}")
        elif registration is not None:
            _, differences = compare_installation(
                checked.path, SkillAgent.CODEX, registration.entry()
            )
            problems.extend(differences)
        shadows = [
            _copy_brief(copy)
            for copy in scan.copies
            if copy.root.loaded and (checked is None or copy.path != checked.path)
        ]
        result = MISMATCH if problems else SHADOWED if shadows else MATCH
        print_json(
            {
                "type": "check",
                "result": result,
                "skill": skill,
                "revision": revision,
                "install_id": install_id,
                "engagement_id": engagement_id,
                "registration_id": None if registration is None else registration.registration_id,
                "path": None if checked is None else str(checked.path),
                "scope": None if checked is None else checked.root.location.value,
                "loaded": None if checked is None else checked.root.loaded,
                "problems": problems,
                "shadows": shadows,
                "order": ORDER_UNKNOWN,
                "scan_problems": scan.problems,
            }
        )
        return EXIT_SUCCEEDED if result == MATCH else EXIT_FAILED


# --- helpers ------------------------------------------------------------------------------------


def _absolute(text: str) -> Path:
    return Path(os.path.abspath(text))  # noqa: PTH100 - normalizes without resolving links


def _home() -> Path:
    return Path.home()


def _codex_home(env: Mapping[str, str]) -> Path:
    configured = env.get("CODEX_HOME")
    return _absolute(configured) if configured else _home() / ".codex"


def _codex_root(scope: SkillScope, engagement_id: str, target: str | None) -> Path:
    """Where ``install --agent codex`` writes at *scope*, or *target*."""
    if target is not None:
        return _absolute(target)
    if scope is SkillScope.REPOSITORY:
        root = repository_root(Path.cwd())
        if root is None:  # checked before any request
            raise InstallationError("invalid_installation", "not inside a git repository")
        return root / ".agents" / "skills"
    if scope is SkillScope.USER:
        return _codex_home(os.environ) / "skills"
    return engagement_root(_home(), engagement_id)


def _installed(outcome: InstallOutcome, agent: SkillAgent) -> dict[str, Any]:
    manifest = outcome.installation.manifest
    return {
        "type": "installed",
        "agent": agent.value,
        "skill": manifest.skill,
        "scope": manifest.scope.value,
        "path": str(outcome.path),
        "install_id": manifest.install_id,
        "revision": manifest.revision,
        "engagement_id": manifest.engagement_id,
        "written": outcome.written,
        "replaced": None if outcome.replaced is None else outcome.replaced.install_id,
    }


def _registrations(
    client: SessionClient,
) -> tuple[str | None, list[SkillInstallation]] | ErrorDetail:
    """The open engagement and its registrations, as the host lists them."""
    document = client.skill_installations()
    if isinstance(document, ErrorDetail):
        return document
    items = document.get("installations")
    engagement_id = document.get("engagement_id")
    registrations: list[SkillInstallation] = []
    for item in items if isinstance(items, list) else []:
        try:
            registrations.append(SkillInstallation.from_dict(item))
        except ValueError as exc:
            return ErrorDetail(ErrorCode.INVALID_RESPONSE, f"Invalid registration ({exc}).")
    return (engagement_id if isinstance(engagement_id, str) else None), registrations


def _registration_of(
    registrations: Iterable[SkillInstallation], install_id: str, problems: list[str]
) -> SkillInstallation | None:
    """The registration of *install_id*: the active one, else the latest (with the problem)."""
    found = [item for item in registrations if item.install_id == install_id]
    active = [item for item in found if item.is_active]
    if active:
        return active[-1]
    if not found:
        problems.append(f"the host service has no registration of the install id {install_id}")
        return None
    latest = found[-1]
    replaced_by = latest.replaced_by or "nothing"
    problems.append(
        f"the registration of {install_id} is no longer active ({latest.state.value}, replaced "
        f"by {replaced_by})"
    )
    return latest


def _codex_scan(cwd: Path, registrations: Iterable[SkillInstallation]) -> ScanResult:
    """The coordinator's copies in the roots Codex reads, the engagement roots and the paths
    the host registered outside them."""
    home = _home()
    roots = [
        *codex_roots(cwd, home=home, codex_home=_codex_home(os.environ)),
        *engagement_roots(home),
    ]
    scan = find_copies(roots, COORDINATOR_SKILL)
    seen = {_key(copy.path) for copy in scan.copies}
    for item in registrations:
        if item.agent is not SkillAgent.CODEX:
            continue
        path = Path(item.path)
        if _key(path) in seen:
            continue
        copy = read_copy(
            SkillRoot(CopyLocation.REGISTERED, path.parent, loaded=False),
            path,
            COORDINATOR_SKILL,
            scan.problems,
        )
        if copy is not None:
            seen.add(_key(path))
            scan.copies.append(copy)
    return scan


def _key(path: Path) -> str:
    try:
        return str(path.resolve())
    except OSError:
        return str(_absolute(str(path)))


def _install_id_of(copy: FoundCopy) -> str | None:
    if copy.identity is not None:
        return copy.identity[1]
    return None if copy.manifest is None else copy.manifest.install_id


def _revision_of(copy: FoundCopy) -> str | None:
    if copy.identity is not None:
        return copy.identity[0]
    return None if copy.manifest is None else copy.manifest.revision


def _checked_copy(
    copies: Iterable[FoundCopy], install_id: str, registration: SkillInstallation | None
) -> FoundCopy | None:
    """The copy carrying *install_id* in its identity line: the one at the registered path
    when there is one."""
    carrying = [
        copy for copy in copies if copy.identity is not None and copy.identity[1] == install_id
    ]
    if registration is not None:
        registered = _key(Path(registration.path))
        for copy in carrying:
            if _key(copy.path) == registered:
                return copy
    return carrying[0] if carrying else None


def _copy_brief(copy: FoundCopy) -> dict[str, Any]:
    return {
        "path": str(copy.path),
        "scope": copy.root.location.value,
        "install_id": _install_id_of(copy),
        "revision": _revision_of(copy),
    }


def _codex_line(copy: FoundCopy, registrations: list[SkillInstallation] | None) -> dict[str, Any]:
    install_id = _install_id_of(copy)
    registered: bool | None = None
    matches: bool | None = None
    if registrations is not None:
        active = [
            item
            for item in registrations
            if item.is_active and item.agent is SkillAgent.CODEX and item.install_id == install_id
        ]
        registered = bool(active)
        if active:
            _, differences = compare_installation(copy.path, SkillAgent.CODEX, active[-1].entry())
            matches = not differences
    return {
        "type": "copy",
        "agent": SkillAgent.CODEX.value,
        "skill": COORDINATOR_SKILL,
        "scope": copy.root.location.value,
        "root": str(copy.root.path),
        "path": str(copy.path),
        "install_id": install_id,
        "revision": _revision_of(copy),
        "engagement_id": None if copy.manifest is None else copy.manifest.engagement_id,
        "loaded": copy.root.loaded,
        "registered": registered,
        "matches": matches,
        "order": ORDER_UNKNOWN,
    }


def _claude_line(copy: FoundCopy) -> dict[str, Any]:
    return {
        "type": "copy",
        "agent": SkillAgent.CLAUDE.value,
        "skill": WORKER_SKILL,
        "scope": copy.root.location.value,
        "root": str(copy.root.path),
        "path": str(copy.path),
        "install_id": _install_id_of(copy),
        "revision": _revision_of(copy),
        "engagement_id": None if copy.manifest is None else copy.manifest.engagement_id,
        "loaded": copy.root.loaded,
        "registered": None,
        "matches": None,
        "shadow": True,
        "order": ORDER_UNKNOWN,
    }


def _installation_failed(exc: InstallationError) -> int:
    print_json(
        {
            "type": "error",
            "status": "failed",
            "error": {"code": exc.code, "message": exc.message},
        }
    )
    return EXIT_FAILED


def _print_error(detail: ErrorDetail, *, written: str | None = None) -> None:
    """Print *detail* as the command's ``error`` line; *written*: the installation written
    before the host refused to register it."""
    line: dict[str, Any] = {
        "type": "error",
        "status": detail.code.category.value,
        "error": detail.to_dict(),
    }
    if written is not None:
        line["written"] = written
        line["registered"] = False
    print_json(line)


def _failed(detail: ErrorDetail, *, written: str | None = None) -> int:
    """Print *detail* and return ``install``'s exit code for it: 1 for an installation
    conflict, install's outcome that needs ``--replace`` (plan R2 section 6.8), else its
    category's."""
    _print_error(detail, written=written)
    if detail.code is ErrorCode.SKILL_INSTALLATION_CONFLICT:
        return EXIT_FAILED
    return exit_code_for(detail.code.category)
