"""``orbital-control skills enroll PATH`` (plan R2 sections 7.4 and 8.1): an external
installation of the worker skill in the launch sandbox becomes the open engagement's worker
skill.

The host passes the path to the launcher (``enroll_skill``). The launcher refuses an
installation the agent can change (in the project tree, or one the run user may write), checks
its layout and manifest (``orbital-bridge skills install --agent claude --target DIR`` writes
one) and hashes it as it hashes the engagement plugin; the host registers the launcher's
answer, which every decision that creates or selects a session then lists by default. Only
with ``ORBITAL_WORKER_SKILL_SCOPE=external`` on the launcher. The path is the launcher's: it is
sent as given and must be absolute.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from typing import Any

from orbital_core.bridges.utils import SKILL_ENROLLMENTS_PATH
from orbital_core.control.control_client import ControlError
from orbital_core.control.utils import EXIT_SUCCEEDED, CommandContext, print_json


def register(commands: Any) -> None:
    skills = commands.add_parser("skills", help="the worker skill's external installation")
    actions = skills.add_subparsers(dest="action", metavar="ACTION", required=True)
    enroll = actions.add_parser(
        "enroll",
        help="enrol an installation in the launch sandbox, which the launcher hashes",
        description=(
            "Enrol the worker skill's installation at PATH in the launch sandbox (the "
            "directory holding .claude-plugin/ and MANIFEST.json). The launcher must run with "
            "ORBITAL_WORKER_SKILL_SCOPE=external."
        ),
    )
    enroll.add_argument(
        "path", metavar="PATH", help="the installation's absolute path in the launch sandbox"
    )
    enroll.add_argument("--json", action="store_true", help="print the answer as JSON")
    enroll.set_defaults(run=run_enroll)


def run_enroll(args: argparse.Namespace, context: CommandContext) -> int:
    path = args.path
    if not path.startswith("/"):
        raise ControlError(
            f"PATH must be the installation's absolute path in the launch sandbox, not {path!r}"
        )
    document = context.client.post(SKILL_ENROLLMENTS_PATH, {"path": path})
    if args.json:
        print_json(document, context.out)
        return EXIT_SUCCEEDED
    for line in render_enrolment(document):
        context.say(line)
    return EXIT_SUCCEEDED


def render_enrolment(document: Mapping[str, Any]) -> list[str]:
    """The host's answer to an enrolment, as lines."""
    found = document.get("installation")
    installation: Mapping[str, Any] = found if isinstance(found, Mapping) else {}
    files = installation.get("files")
    count = len(files) if isinstance(files, list) else 0
    state = "a new registration" if document.get("created") else "already registered, unchanged"
    return [
        f"Enrolled {installation.get('path')}",
        f"  install id {installation.get('install_id')}, revision "
        f"{installation.get('revision')}, {count} files hashed by the launcher",
        f"  engagement {document.get('engagement_id')}: {state} "
        f"(registration {installation.get('registration_id')})",
        "  Every decision that creates or selects a session lists it by default; the launcher "
        "hashes it again before every launch.",
    ]
