"""Signing your decisions: what you see is what you sign (plan R1a 6.4, 7.3, 7.5).

:class:`DecisionSigner` signs the exact bytes with ``ssh-keygen -Y sign -n
orbital-decision@v1`` and your key (``ORBITAL_OPERATOR_SIGNING_KEY``); a passphrase is asked
on your terminal, or the key comes from your SSH agent.

:func:`sign_and_send` is every signed command's path: parse the bytes the host issued under
the must-understand rules (a document this release cannot fully read is never signed), check
that they are the document you asked for, render every field from them, ask you to type the
first 8 characters of the decision id, sign those same bytes and send them with the
signature. :func:`answer_document` asks for the document answering a Codex request.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from orbital_core.bridges.models.decision_context import DecisionUnsupportedError
from orbital_core.bridges.models.decision_verdict import DecisionVerdict
from orbital_core.bridges.models.operator_decision import (
    SIGNING_NAMESPACE,
    DecisionOperation,
    OperatorDecision,
)
from orbital_core.bridges.models.request_kind import RequestKind
from orbital_core.bridges.models.utils import is_task_id, new_task_id
from orbital_core.bridges.utils import (
    DECISION_DOCUMENTS_PATH,
    DECISIONS_PATH,
    OPERATOR_REQUESTS_PATH,
    SSH_SIGNATURE_BEGIN,
    TOOL_ENVIRONMENT,
    decode_base64,
    encode_base64,
    join_path,
)
from orbital_core.control.control_client import ControlError
from orbital_core.control.utils import CommandContext, render_decision, render_sources

MAX_DOCUMENT_BYTES = 4 * 1024 * 1024
SIGN_TIMEOUT_SECONDS = 300.0
# The decision answering each kind of request.
ANSWERS = {
    RequestKind.CREATE_AND_SELECT: DecisionOperation.CREATE_AND_SELECT,
    RequestKind.SWITCH: DecisionOperation.SWITCH,
}


class SigningError(Exception):
    """The bytes could not be signed (no key, a wrong passphrase, ssh-keygen failed)."""


class DecisionSigner:
    """``ssh-keygen -Y sign`` over exact bytes with your key."""

    def __init__(self, key_path: Path, ssh_keygen: str) -> None:
        self.key_path = key_path
        self.ssh_keygen = ssh_keygen

    def sign(self, raw: bytes) -> str:
        """The armored signature over *raw* in namespace ``orbital-decision@v1``."""
        if not self.key_path.exists() and not Path(f"{self.key_path}.pub").exists():
            raise SigningError(f"there is no signing key at {self.key_path}")
        environment = dict(TOOL_ENVIRONMENT)
        agent = os.environ.get("SSH_AUTH_SOCK")
        if agent:
            environment["SSH_AUTH_SOCK"] = agent
        try:
            result = subprocess.run(  # noqa: S603 - ssh-keygen, resolved at start, no shell
                [
                    self.ssh_keygen,
                    "-Y",
                    "sign",
                    "-q",
                    "-f",
                    str(self.key_path),
                    "-n",
                    SIGNING_NAMESPACE,
                ],
                input=raw,
                capture_output=True,
                env=environment,
                timeout=SIGN_TIMEOUT_SECONDS,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise SigningError(f"ssh-keygen could not sign ({exc})") from None
        signature = result.stdout.decode("ascii", errors="replace")
        if result.returncode != 0 or SSH_SIGNATURE_BEGIN not in signature:
            reason = result.stderr.decode("utf-8", errors="replace").strip()
            raise SigningError(f"ssh-keygen could not sign ({reason or result.returncode})")
        return signature


@dataclass(frozen=True, slots=True)
class IssuedDecision:
    """A document the host issued, parsed from its exact bytes."""

    raw: bytes
    decision: OperatorDecision
    answer: dict[str, Any]


def read_issued(
    answer: Mapping[str, Any],
    *,
    operation: DecisionOperation,
    decision_id: str | None,
    identity: str,
) -> IssuedDecision:
    """Parse the host's answer: the bytes, under the must-understand rules, must be the
    document you asked for (its id, its operation, your principal). Raises ``ControlError``."""
    try:
        raw = decode_base64(answer.get("document"), "the document", limit=MAX_DOCUMENT_BYTES)
    except ValueError as exc:
        raise ControlError(f"the host's document is unreadable: {exc}") from None
    try:
        decision = OperatorDecision.from_bytes(raw)
    except DecisionUnsupportedError as exc:
        raise ControlError(
            f"the document holds something this release does not implement, so it is not "
            f"signed: {exc}",
            code="decision_unsupported",
        ) from None
    except ValueError as exc:
        raise ControlError(f"the document is invalid, so it is not signed: {exc}") from None
    problems = []
    if decision_id is not None and decision.decision_id != decision_id:
        problems.append("its decision id")
    if decision.operation is not operation:
        problems.append("its operation")
    if decision.decided_by != identity:
        problems.append("its principal")
    if problems:
        raise ControlError(
            "the host issued another document than the one asked for ("
            + ", ".join(problems)
            + "); nothing was signed",
            code="decision_mismatch",
        )
    return IssuedDecision(raw, decision, dict(answer))


def answer_document(
    context: CommandContext,
    request_id: str,
    verdict: DecisionVerdict,
    order: Mapping[str, Any],
) -> IssuedDecision:
    """Ask the host for a fresh document answering request *request_id* with *verdict*, and
    *order*'s cutoff, approval expiry and instruction sources for an approval; read it as
    :func:`read_issued` does, and it must answer that request with that verdict. Raises
    ``ControlError``."""
    if not is_task_id(request_id):
        raise ControlError(f"{request_id} is not a request id")
    request = context.client.get(join_path(OPERATOR_REQUESTS_PATH, request_id)).get("request")
    kind = request.get("kind") if isinstance(request, Mapping) else None
    try:
        operation = ANSWERS[RequestKind(str(kind))]
    except (ValueError, KeyError):
        raise ControlError(f"the host's account of request {request_id} is unreadable") from None
    decision_id = new_task_id()
    pairs = [
        ("decision_id", decision_id),
        ("decided_by", context.config.identity),
        ("verdict", verdict.value),
    ]
    pairs.extend(
        (name, str(order[name]))
        for name in ("cutoff", "cutoff_in_seconds", "approval_expires")
        if order.get(name) is not None
    )
    instructions = order.get("instructions")
    if instructions == "all":
        pairs.append(("instructions", "all"))
    elif instructions:
        pairs.extend(("instructions", str(path)) for path in instructions)
    target = f"{join_path(DECISION_DOCUMENTS_PATH, request_id)}?{urlencode(pairs)}"
    issued = read_issued(
        context.client.get(target),
        operation=operation,
        decision_id=decision_id,
        identity=context.config.identity,
    )
    if issued.decision.request_id != request_id or issued.decision.verdict is not verdict:
        raise ControlError(
            "the host issued another document than the one asked for (its request or its "
            "verdict); nothing was signed",
            code="decision_mismatch",
        )
    return issued


def show_issued(context: CommandContext, issued: IssuedDecision) -> None:
    """Render every field of *issued* from its exact bytes, then every instruction source the
    session would load, each marked included or not."""
    for line in render_decision(issued.decision, issued.raw, now=context.now(), zone=context.zone):
        context.say(line)
    sources = issued.answer.get("instruction_sources")
    if isinstance(sources, list):
        for line in render_sources(item for item in sources if isinstance(item, dict)):
            context.say(line)


def sign_and_send(
    context: CommandContext, issued: IssuedDecision, *, route: str = DECISIONS_PATH
) -> dict[str, Any] | None:
    """Render, confirm, sign and send; ``None`` when you did not confirm (nothing sent)."""
    decision = issued.decision
    show_issued(context, issued)
    if not context.confirmed(decision.decision_id):
        context.warn("Not confirmed; nothing was signed or sent.")
        return None
    try:
        signature = context.signer.sign(issued.raw)
    except SigningError as exc:
        raise ControlError(str(exc)) from None
    return context.client.post(
        route, {"document": encode_base64(issued.raw), "signature": signature}
    )
