"""``orbital-control engagement``: create, show, close and rotate-credential (plan R1a 6.2, 7.3,
7.5; D10).

Every change is a signed decision: the host issues the document, you read every field of it,
type the first 8 characters of its id, and the same bytes are signed and sent. The
coordinator credential is issued once, with the answer that created or rotated it: it is
written to ``--credential-out`` (created with mode ``0600``, never overwritten), or printed
once. Install it in the Codex sandbox as ``~/.config/orbital/coordinator.credential``.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from orbital_core.bridges.models.operator_decision import DecisionOperation
from orbital_core.bridges.models.utils import new_task_id
from orbital_core.bridges.utils import (
    CREDENTIAL_ROTATE_PATH,
    DECISION_DOCUMENTS_PATH,
    DECISIONS_PATH,
    SELECTION_PATH,
)
from orbital_core.control.control_client import ControlError
from orbital_core.control.decision_signer import read_issued, sign_and_send
from orbital_core.control.utils import (
    EXIT_FAILED,
    EXIT_SUCCEEDED,
    CommandContext,
    order_time,
    parse_moment,
    print_json,
)


def register(commands: Any) -> None:
    engagement = commands.add_parser("engagement", help="create, show, close or rotate")
    actions = engagement.add_subparsers(dest="action", metavar="ACTION", required=True)
    create = actions.add_parser("create", help="sign an engagement_create decision")
    mode = create.add_mutually_exclusive_group(required=True)
    mode.add_argument("--codex-thread", metavar="ID", help="bind the engagement to thread C")
    mode.add_argument(
        "--compatibility", action="store_true", help="an engagement for v1 clients only"
    )
    create.add_argument("--workdir", metavar="DIR", help="default: the launcher's project root")
    create.add_argument("--label", metavar="TEXT")
    _approval_option(create)
    _credential_option(create)
    create.set_defaults(run=run_create)
    show = actions.add_parser("show", help="the open engagement")
    show.add_argument("--json", action="store_true", help="print it as JSON")
    show.set_defaults(run=run_show)
    close = actions.add_parser("close", help="sign an engagement_close decision")
    _approval_option(close)
    close.set_defaults(run=run_close)
    rotate = actions.add_parser(
        "rotate-credential", help="sign a new coordinator credential for the engagement"
    )
    _approval_option(rotate)
    _credential_option(rotate)
    rotate.set_defaults(run=run_rotate)


def _approval_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--approval-expires", metavar="TIME", help="default: 30 minutes after the document"
    )


def _credential_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--credential-out",
        metavar="FILE",
        type=Path,
        help="write the coordinator credential to FILE (mode 0600) instead of printing it",
    )


def _order(
    context: CommandContext, operation: DecisionOperation, args: argparse.Namespace
) -> dict[str, Any]:
    order: dict[str, Any] = {
        "operation": operation.value,
        "decision_id": new_task_id(),
        "decided_by": context.config.identity,
    }
    if getattr(args, "approval_expires", None):
        order["approval_expires"] = order_time(
            parse_moment(args.approval_expires, "--approval-expires")
        )
    return order


def _decide(
    context: CommandContext,
    order: dict[str, Any],
    operation: DecisionOperation,
    *,
    route: str = DECISIONS_PATH,
) -> dict[str, Any] | None:
    answer = context.client.post(DECISION_DOCUMENTS_PATH, order)
    issued = read_issued(
        answer,
        operation=operation,
        decision_id=order["decision_id"],
        identity=context.config.identity,
    )
    return sign_and_send(context, issued, route=route)


def run_create(args: argparse.Namespace, context: CommandContext) -> int:
    _check_credential_out(args.credential_out)
    order = _order(context, DecisionOperation.ENGAGEMENT_CREATE, args)
    order["mode"] = "compatibility" if args.compatibility else "bound"
    order["codex_thread_id"] = args.codex_thread
    if args.workdir:
        order["workdir"] = args.workdir
    if args.label:
        order["label"] = args.label
    result = _decide(context, order, DecisionOperation.ENGAGEMENT_CREATE)
    if result is None:
        return EXIT_FAILED
    engagement = result.get("engagement") or {}
    context.say(
        f"Engagement {engagement.get('engagement_id')} created ({engagement.get('mode')}), "
        f"decision {result.get('decision_id')} {result.get('state')}."
    )
    return _deliver_credential(context, result, args.credential_out)


def run_show(args: argparse.Namespace, context: CommandContext) -> int:
    snapshot = context.client.get(SELECTION_PATH)
    engagement = snapshot.get("engagement")
    if args.json:
        print_json({"engagement": engagement, "selection": snapshot.get("selection")}, context.out)
        return EXIT_SUCCEEDED
    if not isinstance(engagement, dict):
        context.say("No engagement is open.")
        return EXIT_SUCCEEDED
    for key in ("engagement_id", "mode", "codex_thread_id", "workdir", "label", "created_at"):
        if key in engagement:
            context.say(f"{key}: {engagement.get(key) if engagement.get(key) is not None else '-'}")
    selection = snapshot.get("selection")
    if isinstance(selection, dict):
        context.say(
            f"selection: {selection.get('claude_session_id')} revision {selection.get('revision')}"
        )
    return EXIT_SUCCEEDED


def run_close(args: argparse.Namespace, context: CommandContext) -> int:
    order = _order(context, DecisionOperation.ENGAGEMENT_CLOSE, args)
    result = _decide(context, order, DecisionOperation.ENGAGEMENT_CLOSE)
    if result is None:
        return EXIT_FAILED
    context.say(f"Engagement {result.get('engagement_id')} closed ({result.get('state')}).")
    return EXIT_SUCCEEDED


def run_rotate(args: argparse.Namespace, context: CommandContext) -> int:
    _check_credential_out(args.credential_out)
    order = _order(context, DecisionOperation.CREDENTIAL_ROTATE, args)
    result = _decide(
        context, order, DecisionOperation.CREDENTIAL_ROTATE, route=CREDENTIAL_ROTATE_PATH
    )
    if result is None:
        return EXIT_FAILED
    context.say(f"Coordinator credential rotated ({result.get('state')}).")
    return _deliver_credential(context, result, args.credential_out)


def _check_credential_out(path: Path | None) -> None:
    if path is not None and (path.exists() or path.is_symlink()):
        raise ControlError(f"{path} exists; the credential is never written over a file")


def _deliver_credential(context: CommandContext, result: dict[str, Any], path: Path | None) -> int:
    credential = result.get("credential")
    secret = credential.get("secret") if isinstance(credential, dict) else None
    if not isinstance(secret, str):
        context.warn(
            "The answer carries no credential: it was shown when this decision was first "
            "applied, and is never shown again."
        )
        return EXIT_SUCCEEDED
    generation = credential.get("generation") if isinstance(credential, dict) else None
    if path is not None:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "w", encoding="ascii") as handle:
            handle.write(secret + "\n")
        context.say(f"Coordinator credential, generation {generation}, written to {path}.")
        return EXIT_SUCCEEDED
    context.warn(
        "The coordinator credential is shown once. Install it in the Codex sandbox as "
        "~/.config/orbital/coordinator.credential (mode 0600)."
    )
    context.say(f"coordinator credential (generation {generation}): {secret}")
    return EXIT_SUCCEEDED
