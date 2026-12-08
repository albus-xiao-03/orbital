"""What every part of the launcher reads the same way (plan R1a 5.7, 6.4, 7.4, D23, D32).

- The release copy the launcher runs from, and the files you install with it.
- Claude Code's version, and where it keeps a session's transcript for a project.
- A transcript's head: the digest of its complete entries and the last entry it covers, the
  form of a history pinned at enrollment (section 6.4).
- The managed settings' digest and the digest of ORBITAL's managed hook settings.
- Landlock's ABI on this kernel.
- The record of prompt-release qualification per CLI version, mode and hook-settings digest
  (D32), which an upgrade of the CLI or a change of the hook settings voids (K11).
- The launcher's own check of your signed decision bytes: the must-understand rules before
  anything acts on them, then the signature against its read-only copy of your trusted signers
  (section 6.4).
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import stat
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.decision_context import DecisionUnsupportedError
from orbital_core.bridges.models.dispatch_grant import LaunchMode
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.operator_decision import SIGNING_NAMESPACE, OperatorDecision
from orbital_core.bridges.models.utils import (
    canonical_json,
    is_sha256,
    optional_time,
    read_bool,
    read_enum,
    read_int,
    read_list,
    read_optional_enum,
    read_optional_sha256,
    read_optional_time,
    read_sha256,
    read_str,
    read_str_list,
    require_exact_keys,
    require_object,
    sha256_hex,
)
from orbital_core.bridges.utils import SignatureError, verify_ssh_signature

RELEASE = "R1a"
LAUNCHER_SERVICE = "orbital-launcher"
MANAGED_SETTINGS_PATH = Path("/etc/claude-code/managed-settings.json")
QUALIFICATION_NAME = "qualification.json"
TRUSTED_SIGNERS_NAME = "trusted_signers"
QUALIFICATION_VERSION = 1
MAX_SETTINGS_BYTES = 1024 * 1024
MAX_QUALIFICATION_BYTES = 1024 * 1024
MAX_TRANSCRIPT_BYTES = 1024 * 1024 * 1024
MAX_DECISION_BYTES = 4 * 1024 * 1024
VERSION_TIMEOUT_SECONDS = 30.0
CLAUDE_VERSION_PATTERN = re.compile(r"\s*(\d+\.\d+\.\d+)(?:\s|$)")
# landlock_create_ruleset(2) has the same number on every architecture (generic table).
LANDLOCK_CREATE_RULESET = 444
LANDLOCK_CREATE_RULESET_VERSION = 1


def release_copy_dir() -> Path:
    """The release copy the launcher runs from: the directory that holds ``orbital_core``."""
    return Path(__file__).resolve().parents[2]


def project_slug(project_root: str) -> str:
    """Claude Code's directory name for a project: every character but ASCII letters and
    digits becomes ``-`` (``/work/app`` gives ``-work-app``)."""
    return re.sub(r"[^A-Za-z0-9]", "-", project_root)


def transcript_path(home: Path, project_root: str, session_id: str) -> Path:
    """Where Claude Code, run by the user whose home is *home*, keeps *session_id*'s
    transcript for the project at *project_root*."""
    return home / ".claude" / "projects" / project_slug(project_root) / f"{session_id}.jsonl"


def claude_version(claude_bin: Path, environment: Mapping[str, str]) -> str | None:
    """``claude --version`` (``2.1.336 (Claude Code)``) as ``2.1.336``, or ``None`` when the
    binary cannot run or prints something else."""
    try:
        result = subprocess.run(  # noqa: S603 - the configured binary, no shell
            [str(claude_bin), "--version"],
            env=dict(environment),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=VERSION_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    match = CLAUDE_VERSION_PATTERN.match(result.stdout.decode("utf-8", errors="replace"))
    return None if match is None else match.group(1)


def landlock_abi() -> int | None:
    """Landlock's ABI version on this kernel, or ``None`` when Landlock is unavailable."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
    except OSError:
        return None
    syscall = libc.syscall
    syscall.restype = ctypes.c_long
    result = syscall(
        ctypes.c_long(LANDLOCK_CREATE_RULESET),
        ctypes.c_void_p(None),
        ctypes.c_size_t(0),
        ctypes.c_uint32(LANDLOCK_CREATE_RULESET_VERSION),
    )
    return int(result) if result > 0 else None


def read_regular_file(path: Path, limit: int, what: str) -> bytes:
    """The bytes of the regular file at *path*, not through a symbolic link, at most *limit*
    bytes; raises ``OSError`` or ``ValueError``."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"{what} {path} is not a regular file")
        if info.st_size > limit:
            raise ValueError(f"{what} {path} exceeds {limit} bytes")
        chunks = []
        remaining = limit + 1
        while remaining > 0:
            chunk = os.read(descriptor, min(remaining, 1024 * 1024))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
    finally:
        os.close(descriptor)
    data = b"".join(chunks)
    if len(data) > limit:
        raise ValueError(f"{what} {path} exceeds {limit} bytes")
    return data


# --- transcripts -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TranscriptHead:
    """A transcript's head: the SHA-256 of its complete lines, the ``uuid`` of the last entry
    that has one (``through``), and how many bytes and entries the digest covers."""

    sha256: str
    through: str
    size: int
    entries: int

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "sha256": self.sha256,
            "through": self.through,
            "bytes": self.size,
            "entries": self.entries,
        }


def transcript_head(path: Path) -> TranscriptHead | None:
    """The head of the transcript at *path*, or ``None`` when there is no such regular file
    or no complete entry with a ``uuid``. A partial last line (an entry still being written)
    is not covered."""
    try:
        data = read_regular_file(path, MAX_TRANSCRIPT_BYTES, "the transcript")
    except FileNotFoundError:
        return None
    end = data.rfind(b"\n") + 1
    covered = data[:end]
    lines = [line for line in covered.split(b"\n") if line.strip()]
    through = None
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        value = entry.get("uuid") if isinstance(entry, dict) else None
        if isinstance(value, str) and value.strip():
            through = value
            break
    if through is None:
        return None
    return TranscriptHead(sha256_hex(covered), through, len(covered), len(lines))


# --- managed settings ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ManagedSettings:
    """The managed settings file as the launcher read it: its digest, and the digest of
    ORBITAL's managed hook settings (the canonical JSON of its ``hooks``), which a
    qualification record names (D32)."""

    path: Path
    sha256: str
    hook_settings_sha256: str
    document: dict[str, Any]


def read_managed_settings(path: Path = MANAGED_SETTINGS_PATH) -> ManagedSettings | None:
    """Read and digest the managed settings; ``None`` when the file does not exist. Raises
    ``ValueError`` when it is not a JSON object or not a regular file."""
    try:
        raw = read_regular_file(path, MAX_SETTINGS_BYTES, "the managed settings")
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ValueError(f"the managed settings {path} cannot be read ({exc})") from None
    try:
        document = json.loads(raw)
    except ValueError:
        raise ValueError(f"the managed settings {path} are not JSON") from None
    if not isinstance(document, dict):
        raise ValueError(f"the managed settings {path} are not a JSON object")
    return ManagedSettings(path, sha256_hex(raw), hook_settings_digest(document), document)


def hook_settings_digest(settings: Mapping[str, Any]) -> str:
    """SHA-256 of the canonical JSON of the settings' ``hooks`` (``null`` when absent)."""
    return sha256_hex(canonical_json({"hooks": settings.get("hooks")}))


# --- qualification (D32) ---------------------------------------------------------------------


class QualificationError(ValueError):
    """The qualification record cannot be read; no mode counts as qualified."""


class QualificationBasis(StrEnum):
    """``gate``: the gate shown to block each failure kind (RG-1 ... RG-3). ``barrier``: the
    launcher's own check immediately before it hands the bytes over, with the CLI shown unable
    to submit them earlier (F-1, or R3's F-L)."""

    GATE = "gate"
    BARRIER = "barrier"


@dataclass(frozen=True, slots=True)
class QualificationRecord:
    """One record: a CLI version, a mode and a hook-settings digest, qualified or not, with
    the evidence's run ids and, where the runs observed it, the built-in tool set's digest
    that version reports (``context.tools.builtin_sha256``)."""

    claude_code: str
    mode: LaunchMode
    hook_settings_sha256: str
    qualified: bool
    basis: QualificationBasis | None
    run_ids: tuple[str, ...]
    builtin_tools_sha256: str | None = None
    recorded_at: datetime | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "claude_code",
            "mode",
            "hook_settings_sha256",
            "qualified",
            "basis",
            "run_ids",
            "builtin_tools_sha256",
            "recorded_at",
        }
    )

    def __post_init__(self) -> None:
        if not CLAUDE_VERSION_PATTERN.fullmatch(self.claude_code):
            raise ValueError("claude_code must be a version such as 2.1.336")
        if not isinstance(self.mode, LaunchMode):
            raise ValueError("mode must be a LaunchMode")
        if not is_sha256(self.hook_settings_sha256):
            raise ValueError("hook_settings_sha256 must be a SHA-256 digest")
        if not isinstance(self.qualified, bool):
            raise ValueError("qualified must be a boolean")
        if self.qualified and (self.basis is None or not self.run_ids):
            raise ValueError("a qualified record names its basis and its evidence's run ids")
        if self.builtin_tools_sha256 is not None and not is_sha256(self.builtin_tools_sha256):
            raise ValueError("builtin_tools_sha256 must be a SHA-256 digest")

    def void_reason(self, claude_code: str | None, hook_settings_sha256: str | None) -> str | None:
        """Why the record does not apply to the running configuration, or ``None``."""
        if claude_code != self.claude_code:
            return "claude_code_changed"
        if hook_settings_sha256 != self.hook_settings_sha256:
            return "hook_settings_changed"
        return None

    def to_dict(self) -> dict[str, Any]:
        """Wire form, as ``GET /l1/hello`` reports it."""
        return {
            "claude_code": self.claude_code,
            "mode": self.mode.value,
            "hook_settings_sha256": self.hook_settings_sha256,
            "qualified": self.qualified,
            "basis": None if self.basis is None else self.basis.value,
            "run_ids": list(self.run_ids),
            "builtin_tools_sha256": self.builtin_tools_sha256,
            "recorded_at": optional_time(self.recorded_at),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse one record."""
        what = "qualification record"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            claude_code=read_str(document, "claude_code", what),
            mode=read_enum(document, "mode", LaunchMode, what),
            hook_settings_sha256=read_sha256(document, "hook_settings_sha256", what),
            qualified=read_bool(document, "qualified", what),
            basis=read_optional_enum(document, "basis", QualificationBasis, what),
            run_ids=tuple(read_str_list(document, "run_ids", what)),
            builtin_tools_sha256=read_optional_sha256(document, "builtin_tools_sha256", what),
            recorded_at=read_optional_time(document, "recorded_at", what),
        )


def load_qualification(path: Path) -> tuple[QualificationRecord, ...]:
    """The records in *path* (``{"version": 1, "records": [...]}``); none when the file does
    not exist. Raises :class:`QualificationError` for anything else that is not such a file."""
    try:
        raw = read_regular_file(path, MAX_QUALIFICATION_BYTES, "the qualification record")
    except FileNotFoundError:
        return ()
    except (OSError, ValueError) as exc:
        raise QualificationError(str(exc)) from None
    try:
        document = require_object(json.loads(raw), "the qualification record")
        require_exact_keys(document, frozenset({"version", "records"}), "the qualification record")
        version = read_int(document, "version", "the qualification record")
        if version != QUALIFICATION_VERSION:
            raise ValueError(f"version {version} is not implemented")
        records = tuple(
            QualificationRecord.from_dict(item)
            for item in read_list(document, "records", "the qualification record")
        )
    except ValueError as exc:
        raise QualificationError(f"the qualification record {path} is invalid: {exc}") from None
    keys = [(record.claude_code, record.mode, record.hook_settings_sha256) for record in records]
    if len(set(keys)) != len(keys):
        raise QualificationError(
            f"the qualification record {path} holds two records for one version, mode and "
            "hook-settings digest"
        )
    return records


def qualification_document(records: tuple[QualificationRecord, ...]) -> dict[str, Any]:
    """The file form of *records*, for the harness and for you to install."""
    return {"version": QUALIFICATION_VERSION, "records": [record.to_dict() for record in records]}


# --- signed decisions (section 6.4) ------------------------------------------------------------


class DecisionCheckError(Exception):
    """Signed bytes the launcher refuses before anything acts on them."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class CheckedDecision:
    """A document that passed the launcher's own checks, and the key that signed it."""

    decision: OperatorDecision
    raw: bytes
    fingerprint: str


def check_signed_decision(
    raw: bytes,
    signature: str,
    *,
    trusted_signers: Path,
    ssh_keygen: str,
    now: datetime,
    skew: timedelta,
) -> CheckedDecision:
    """Section 6.4 at the launcher, on the exact bytes the host forwarded.

    First the must-understand rules: version 1 only, no unknown field, no ``context`` or
    ``history`` of a version this release does not implement (``decision_unsupported``), and
    a well-formed document (``decision_invalid``). Then the signature, for ``decided_by`` in
    namespace ``orbital-decision@v1``, against the launcher's own copy of your trusted signers
    as of ``decided_at``, which may not lie beyond the skew after *now*
    (``decision_signature_invalid``). Raises :class:`DecisionCheckError`.
    """
    if not isinstance(raw, bytes) or not raw:
        raise DecisionCheckError(ErrorCode.DECISION_INVALID, "the decision document is empty")
    if len(raw) > MAX_DECISION_BYTES:
        raise DecisionCheckError(ErrorCode.DECISION_INVALID, "the decision document is too large")
    try:
        decision = OperatorDecision.from_bytes(raw)
    except DecisionUnsupportedError as exc:
        raise DecisionCheckError(ErrorCode.DECISION_UNSUPPORTED, str(exc)) from None
    except ValueError as exc:
        raise DecisionCheckError(ErrorCode.DECISION_INVALID, str(exc)) from None
    if decision.decided_at > now + skew:
        raise DecisionCheckError(
            ErrorCode.DECISION_SIGNATURE_INVALID,
            "decided_at lies in the future beyond the skew window",
        )
    if not trusted_signers.is_file():
        raise DecisionCheckError(
            ErrorCode.DECISION_SIGNATURE_INVALID,
            f"the launcher holds no trusted signers at {trusted_signers}",
        )
    try:
        fingerprint = verify_ssh_signature(
            raw,
            signature,
            principal=decision.decided_by,
            namespace=SIGNING_NAMESPACE,
            allowed_signers=trusted_signers,
            verify_time=decision.decided_at,
            ssh_keygen=ssh_keygen,
        )
    except SignatureError as exc:
        raise DecisionCheckError(ErrorCode.DECISION_SIGNATURE_INVALID, str(exc)) from None
    return CheckedDecision(decision, raw, fingerprint)
