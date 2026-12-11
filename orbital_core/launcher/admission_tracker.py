"""Admission evidence from Claude Code's print-mode output (plan R1a 5.7, 8.2 step 4, 8.4; D26).

The launcher reads the process's standard output, stream-json, line by line, and keeps what
the release check, the admission record and the outcome need:

- ``init`` (``system``/``init``): the session it reports, which must be the dispatch's target;
  its other fields are recorded as names, counts and digests.
- **Admission** is the main conversation's first ``stream_event`` ``message_start`` after the
  prompt's release that carries the provider's message id: a provider-originated response
  start. It is reported only once ``init`` has reported the target (a ``message_start`` that
  precedes ``init`` waits for it). Start-up, ``init``, ``SessionStart``, the release, hooks,
  silence, a ``message_start`` before the release or of a subagent (``parent_tool_use_id``
  set), and any line naming another session never admit.
- ``result``: the final record, kept whole in memory for the outcome; the record holds only
  its subtype, flags, counts and the digest and size of its text, and from R2 the executor
  report's fields (R2 section 6.5; D10): ``terminal_reason``, ``duration_ms`` and the
  permission denials counted by tool name, never a tool's input.
- A provider error with no response: a ``result`` that reports an API error when no response
  started (delivery ``provider_error``).

The text of prompts and responses never enters an event's detail.
"""

from __future__ import annotations

import hashlib
import json
import signal
import threading
from dataclasses import dataclass, field
from typing import Any

from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.executor_report import fold_denials

MAX_LINE_BYTES = 32 * 1024 * 1024
EXCERPT_CHARS = 1000

INIT = "init"
ADMISSION = "admission"
RESPONSE_BEFORE_RELEASE = "response_before_release"
SESSION_MISMATCH = "session_mismatch"
RESULT = "result"
MAX_INIT_NAMES = 1000
MAX_INIT_PATH = 4096
UNREADABLE = "stdout_unreadable"


@dataclass(frozen=True, slots=True)
class TrackerEvent:
    """Something the launcher records from the process's output."""

    kind: str
    detail: dict[str, Any]


@dataclass(slots=True)
class AdmissionTracker:
    """One dispatch's print-mode output, read in order (thread-safe)."""

    session_id: str
    init: dict[str, Any] | None = None
    # What init lists by name (tools, MCP servers, agents, skills, plugins, slash commands,
    # output style), and the paths it reports for plugins and skills: an activation's context
    # check compares it with your signed context and the run's worker plugin (R2 8.1).
    init_lists: dict[str, Any] | None = None
    released_prompt_id: str | None = None
    admitted_message_id: str | None = None
    pending_message_id: str | None = None
    result: dict[str, Any] | None = None
    mismatched_session: str | None = None
    responses: int = 0
    unreadable: int = 0
    lines: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _init_seen: threading.Event = field(default_factory=threading.Event)

    @property
    def init_session_id(self) -> str | None:
        return None if self.init is None else self.init.get("session_id")

    @property
    def init_matched(self) -> bool:
        return self.init_session_id == self.session_id

    def wait_init(self, timeout: float) -> bool:
        """Wait up to *timeout* seconds for ``init``; ``True`` once it has arrived."""
        return self._init_seen.wait(timeout)

    def mark_released(self, prompt_id: str) -> None:
        """The prompt gate released the prompt (recorded before the hook is answered)."""
        with self._lock:
            if self.released_prompt_id is None:
                self.released_prompt_id = prompt_id

    def feed(self, raw: bytes) -> list[TrackerEvent]:
        """Read one output line; returns what to record, in order."""
        with self._lock:
            self.lines += 1
            try:
                document = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                document = None
            if not isinstance(document, dict):
                self.unreadable += 1
                if self.unreadable == 1:
                    return [TrackerEvent(UNREADABLE, {"line": self.lines, "bytes": len(raw)})]
                return []
            return self._read(document)

    def _read(self, document: dict[str, Any]) -> list[TrackerEvent]:
        kind = document.get("type")
        events: list[TrackerEvent] = []
        reported = document.get("session_id")
        if kind == "system" and document.get("subtype") == "init":
            if self.init is None:
                self.init = init_summary(document)
                self.init_lists = init_lists(document)
                self._init_seen.set()
                events.append(TrackerEvent(INIT, dict(self.init, matched=self.init_matched)))
                if not self.init_matched:
                    events.extend(self._mismatch(reported, kind))
                elif self.pending_message_id is not None:
                    events.append(self._admit(self.pending_message_id, waited_for_init=True))
            return events
        if isinstance(reported, str) and reported != self.session_id:
            return self._mismatch(reported, kind)
        if kind == "stream_event":
            event = document.get("event")
            if not isinstance(event, dict) or event.get("type") != "message_start":
                return events
            message = event.get("message")
            message_id = message.get("id") if isinstance(message, dict) else None
            if document.get("parent_tool_use_id") is not None:
                return events
            self.responses += 1
            if not isinstance(message_id, str) or not message_id.strip():
                return events
            if self.released_prompt_id is None:
                events.append(
                    TrackerEvent(RESPONSE_BEFORE_RELEASE, {"provider_message_id": message_id})
                )
                return events
            if self.admitted_message_id is not None or self.pending_message_id is not None:
                return events
            if self.init is None:
                self.pending_message_id = message_id
                return events
            if self.init_matched:
                events.append(self._admit(message_id, waited_for_init=False))
            return events
        if kind == "result":
            if self.result is None:
                self.result = dict(document)
                events.append(TrackerEvent(RESULT, result_summary(document)))
            return events
        return events

    def _mismatch(self, reported: object, kind: object) -> list[TrackerEvent]:
        if self.mismatched_session is not None:
            return []
        self.mismatched_session = reported if isinstance(reported, str) else "(none)"
        detail = {"reported": _short(reported), "record_type": _short(kind)}
        return [TrackerEvent(SESSION_MISMATCH, detail)]

    def _admit(self, message_id: str, *, waited_for_init: bool) -> TrackerEvent:
        self.admitted_message_id = message_id
        self.pending_message_id = None
        return TrackerEvent(
            ADMISSION,
            {
                "provider_message_id": message_id,
                "prompt_id": self.released_prompt_id,
                "waited_for_init": waited_for_init,
            },
        )

    def provider_error(self) -> bool:
        """``True`` when the result reports an API error and no response started."""
        with self._lock:
            return (
                self.result is not None
                and self.responses == 0
                and self.admitted_message_id is None
                and api_error(self.result)
            )


def init_lists(document: dict[str, Any]) -> dict[str, Any]:
    """The names ``init`` lists: strings as they are, objects by their ``name`` (at most
    :data:`MAX_INIT_NAMES` of each), and the output style; and under ``paths``, for plugins and
    skills reported as objects with a ``path``, each name with its path (R2 section 8.1: the
    worker plugin is allowed only from the run's plugin directory)."""
    lists: dict[str, Any] = {}
    paths: dict[str, list[list[str]]] = {"plugins": [], "skills": []}
    for name in ("tools", "mcp_servers", "agents", "skills", "plugins", "slash_commands"):
        value = document.get(name)
        names: list[str] = []
        for item in value if isinstance(value, list) else []:
            path = None
            if isinstance(item, dict):
                path = item.get("path")
                item = item.get("name")
            if isinstance(item, str) and len(names) < MAX_INIT_NAMES:
                names.append(item[:200])
                if name in paths and isinstance(path, str):
                    paths[name].append([item[:200], path[:MAX_INIT_PATH]])
        lists[name] = names
    style = document.get("output_style")
    lists["output_style"] = style if isinstance(style, str) else None
    lists["paths"] = paths
    return lists


def init_summary(document: dict[str, Any]) -> dict[str, Any]:
    """``init`` as the record keeps it: the session, the credential source, the model and
    the names and counts of what the session loaded (digests of the lists)."""
    summary: dict[str, Any] = {
        "session_id": document.get("session_id")
        if isinstance(document.get("session_id"), str)
        else None,
        "api_key_source": _short(document.get("apiKeySource")),
        "model": _short(document.get("model")),
        "permission_mode": _short(document.get("permissionMode")),
        "output_style": _short(document.get("output_style")),
    }
    for name in ("tools", "mcp_servers", "slash_commands", "agents", "skills", "plugins"):
        value = document.get(name)
        if isinstance(value, list):
            summary[name] = {"count": len(value), "sha256": _digest(value)}
        else:
            summary[name] = None
    cwd = document.get("cwd")
    summary["cwd_sha256"] = (
        hashlib.sha256(cwd.encode("utf-8")).hexdigest() if isinstance(cwd, str) else None
    )
    return summary


def result_summary(document: dict[str, Any]) -> dict[str, Any]:
    """``result`` without its text: subtype, flags, counts, the text's digest and size, and
    the executor report's fields: ``terminal_reason``, ``duration_ms`` and
    ``denials_by_tool`` (:func:`denials_by_tool`). ``permission_denials`` stays the count."""
    text = document.get("result")
    encoded = text.encode("utf-8") if isinstance(text, str) else None
    denials = document.get("permission_denials")
    errors = document.get("errors")
    duration = _count(document.get("duration_ms"))
    return {
        "terminal_reason": _short(document.get("terminal_reason")),
        "duration_ms": None if duration is None or duration < 0 else duration,
        "denials_by_tool": denials_by_tool(denials),
        "subtype": _short(document.get("subtype")),
        "is_error": document.get("is_error")
        if isinstance(document.get("is_error"), bool)
        else None,
        "session_id": document.get("session_id")
        if isinstance(document.get("session_id"), str)
        else None,
        "num_turns": _count(document.get("num_turns")),
        "stop_reason": _short(document.get("stop_reason")),
        "api_error_status": _count(document.get("api_error_status")),
        "api_error": api_error(document),
        "result_sha256": None if encoded is None else hashlib.sha256(encoded).hexdigest(),
        "result_bytes": None if encoded is None else len(encoded),
        "permission_denials": len(denials) if isinstance(denials, list) else None,
        "errors": len(errors) if isinstance(errors, list) else None,
    }


def denials_by_tool(denials: object) -> list[dict[str, Any]] | None:
    """A ``result``'s ``permission_denials`` counted by tool name (R2 D10): ``[{"tool_name",
    "count"}]`` as :func:`fold_denials` lists them; ``None`` when the line carries no list.
    Only each denial's ``tool_name`` is read, never its input."""
    if not isinstance(denials, list):
        return None
    counts: dict[str, int] = {}
    for item in denials:
        name = item.get("tool_name") if isinstance(item, dict) else None
        key = name if isinstance(name, str) else ""
        counts[key] = counts.get(key, 0) + 1
    return [denial.to_dict() for denial in fold_denials(counts)]


def api_error(document: dict[str, Any]) -> bool:
    """Whether a ``result`` reports an error from the provider's API."""
    if document.get("is_error") is not True:
        return False
    status = document.get("api_error_status")
    if isinstance(status, int) and not isinstance(status, bool):
        return True
    text = document.get("result")
    if isinstance(text, str) and text.lstrip().startswith("API Error"):
        return True
    errors = document.get("errors")
    return isinstance(errors, list) and any(
        isinstance(item, str) and item.lstrip().startswith("API Error") for item in errors
    )


def _short(value: object) -> str | None:
    return value if isinstance(value, str) and len(value) <= 200 else None


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()


# --- the outcome (R1's success rule, section 8.2 step 5) ------------------------------------------


@dataclass(frozen=True, slots=True)
class ResultClass:
    """What the final ``result`` and the exit status establish: success with the response
    text, or an error code and its message."""

    error_code: ErrorCode | None
    message: str | None
    response: str | None


def classify_result(
    *, session_id: str, result: dict[str, Any] | None, exit_code: int | None, stderr_tail: str
) -> ResultClass:
    """R1's success rule on the final ``result``, which must report the dispatch's session:
    exit status 0 **and** a result object with ``is_error: false``, ``subtype: "success"``,
    a string ``result`` and, when present, ``terminal_reason: "completed"``."""
    ended = exit_description(exit_code)
    if result is None:
        if exit_code != 0:
            return ResultClass(
                ErrorCode.EXECUTOR_FAILED,
                f"Claude Code {ended} without a result. stderr: {stderr_tail or '(empty)'}",
                None,
            )
        return ResultClass(
            ErrorCode.INVALID_EXECUTOR_OUTPUT,
            "Claude Code exited with status 0 without a result record.",
            None,
        )
    is_error = result.get("is_error")
    subtype = result.get("subtype")
    text = result.get("result")
    terminal_reason = result.get("terminal_reason")
    if not isinstance(is_error, bool) or not isinstance(subtype, str):
        return ResultClass(
            ErrorCode.INVALID_EXECUTOR_OUTPUT,
            "Claude Code's result lacks a boolean is_error or a string subtype.",
            None,
        )
    if result.get("session_id") != session_id:
        return ResultClass(
            ErrorCode.SESSION_MISMATCH,
            "Claude Code's result reports another session than the dispatch's.",
            None,
        )
    if (
        isinstance(text, str)
        and is_error is False
        and subtype == "success"
        and terminal_reason in (None, "completed")
    ):
        if exit_code == 0:
            return ResultClass(None, None, text)
        return ResultClass(
            ErrorCode.EXECUTOR_FAILED,
            f"Claude Code reported success but {ended}; this is not treated as success.",
            None,
        )
    return ResultClass(ErrorCode.CLAUDE_ERROR, describe_error(result, exit_code), None)


def describe_error(document: dict[str, Any], exit_code: int | None) -> str:
    """The message for a result that does not report success (R1's wording)."""
    details = [
        f"{key}={document[key]}"
        for key in ("terminal_reason", "api_error_status", "subtype")
        if document.get(key) is not None
    ]
    if document.get("is_error") is True:
        details.append("is_error=true")
    message = (
        f"Claude Code reported an error ({', '.join(details)}; it {exit_description(exit_code)})"
    )
    text = document.get("result")
    if isinstance(text, str) and text.strip():
        message += f": {excerpt(text)}"
    errors = document.get("errors")
    if errors:
        message += f" Errors: {excerpt(json.dumps(errors, ensure_ascii=False))}"
    return message


def exit_description(exit_code: int | None) -> str:
    """How the process ended, for messages."""
    if exit_code is None:
        return "did not report an exit status"
    if exit_code < 0:
        try:
            return f"was killed by {signal.Signals(-exit_code).name}"
        except ValueError:
            return f"was killed by signal {-exit_code}"
    return f"exited with status {exit_code}"


def excerpt(text: str, limit: int = EXCERPT_CHARS) -> str:
    """*text* without surrounding whitespace, cut to *limit* characters."""
    text = text.strip()
    return text if len(text) <= limit else text[:limit] + " ..."
