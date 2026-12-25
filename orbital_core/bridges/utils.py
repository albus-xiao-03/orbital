"""Helpers shared by every ORBITAL component: API paths, strict JSON and base64, URLs and
addresses, secret files, SSH signature verification, environment readers, and the process
facilities the launcher, the relay and the executor share (boot clock, interface address,
non-dumpable, child environments, the exclusive lock of D8).

The host service, the launcher, the relay, the executor, ``orbital-control`` and the Codex-side
client all import this module, so it depends on nothing else in the package.
"""

from __future__ import annotations

import base64
import binascii
import ctypes
import fcntl
import json
import math
import os
import re
import socket
import stat
import struct
import subprocess
import time
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Any
from urllib.parse import urlsplit

SERVICE_NAME = "orbital-bridge"
JSON_CONTENT_TYPE = "application/json; charset=utf-8"

# The agent gateway (coordinator credential): R1's task API, unchanged ...
TASKS_PATH = "/v1/tasks"
HEALTH_PATH = "/v1/health"
# ... and the continuity-aware agent API (plan R1a section 7.2), also read on the operator socket.
V2_PREFIX = "/v2/"
CAPABILITIES_PATH = "/v2/capabilities"
SELECTION_PATH = "/v2/selection"
TRANSITIONS_PATH = "/v2/transitions"
SESSIONS_PATH = "/v2/sessions"
V2_TASKS_PATH = "/v2/tasks"
SESSION_REQUESTS_PATH = "/v2/session-requests"
WITHDRAW = "withdraw"
# R2 (section 7.1): Codex-side skill installations, registered and listed for the engagement.
SKILL_INSTALLATIONS_PATH = "/v2/skills/installations"

# The operator interface, only on the host service's Unix socket (section 7.3).
OPERATOR_PREFIX = "/v2/operator/"
OPERATOR_REQUESTS_PATH = "/v2/operator/requests"
DECISION_DOCUMENTS_PATH = "/v2/operator/decision-documents"
EXTENSION_DOCUMENT_PATH = "/v2/operator/decision-documents/extension"
DECISIONS_PATH = "/v2/operator/decisions"
HOLDS_PATH = "/v2/operator/holds"
TIMELINE_PATH = "/v2/operator/timeline"
OPERATOR_EXECUTOR_PATH = "/v2/operator/executor"
OPERATOR_LAUNCHER_PATH = "/v2/operator/launcher"
OPERATOR_RELAY_PATH = "/v2/operator/relay"
OPERATOR_TRANSITIONS_PATH = "/v2/operator/transitions"
ABORT = "abort"
CREDENTIAL_ROTATE_PATH = "/v2/operator/coordinator-credential/rotate"
# R2 (section 7.1): an external worker skill installation you enrol, hashed by the launcher.
SKILL_ENROLLMENTS_PATH = "/v2/operator/skills/enrollments"
# R3 (D9): the engagement's execution mode, shown and switched by ``orbital-control mode``.
OPERATOR_MODE_PATH = "/v2/operator/mode"

# The component links, each authenticated with its own key (section 7.4): the host calls them.
LAUNCHER_PREFIX = "/l1/"
LAUNCHER_HELLO_PATH = "/l1/hello"
LAUNCHER_LEASE_PATH = "/l1/lease"
LAUNCHER_COMMANDS_PATH = "/l1/commands"
LAUNCHER_DISPATCHES_PATH = "/l1/dispatches"
LAUNCHER_TRANSITIONS_PATH = "/l1/transitions"
LAUNCHER_EXTENSIONS_PATH = "/l1/extensions"
LAUNCHER_STATE_PATH = "/l1/state"
LAUNCHER_CONTEXT_PATH = "/l1/context"
# R3 (section 6.1): below it, a terminal's output from an offset and its screen.
LAUNCHER_TERMINALS_PATH = "/l1/terminals"
EXECUTOR_PREFIX = "/x1/"
EXECUTOR_HELLO_PATH = "/x1/hello"
EXECUTOR_LEASE_PATH = "/x1/lease"
EXECUTOR_COMMANDS_PATH = "/x1/commands"
EXECUTOR_STATE_PATH = "/x1/state"
RELAY_PREFIX = "/r1/"
RELAY_HELLO_PATH = "/r1/hello"
RELAY_ATTESTATIONS_PATH = "/r1/attestations"
CONSUME = "consume"
# R3 (section 6.1): the relay's terminals. Below a terminal's path on the launcher or the
# relay: its output from an offset and its screen; on the relay also its input and its size.
RELAY_TERMINALS_PATH = "/r1/terminals"
TERMINAL_OUTPUT = "output"
TERMINAL_SCREEN = "screen"
TERMINAL_INPUT = "input"
TERMINAL_RESIZE = "resize"
# R3 (section 6.10): below it, the outcome the relay recorded for a command, by its request id.
RELAY_COMMANDS_PATH = "/r1/commands"
# The exec link: the launcher's exec client to the exec service, with a per-dispatch exec token.
EXEC_PREFIX = "/e1/"

SEGMENT_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
MAX_SECRET_BYTES = 4096
# An armored SSH signature from an Ed25519 key is about 300 bytes; this bound also keeps the
# whole signature inside one pipe buffer, which is written before ssh-keygen starts.
MAX_SIGNATURE_BYTES = 4096
SSH_SIGNATURE_BEGIN = "-----BEGIN SSH SIGNATURE-----"
SSH_SIGNATURE_END = "-----END SSH SIGNATURE-----"
SSH_KEYGEN_TIMEOUT_SECONDS = 10.0
# Every child gets an explicit environment without ORBITAL credentials (D18).
TOOL_ENVIRONMENT: Mapping[str, str] = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
_GOOD_SIGNATURE = re.compile(
    r'Good "(?P<namespace>[^"\r\n]*)" signature for (?P<principal>\S+) '
    r"with (?P<kind>\S+) key (?P<fingerprint>\S+)"
)


class SignatureError(ValueError):
    """A signature that does not verify, or cannot be checked; the message says which."""


def task_path(task_id: str) -> str:
    """Return the path of one task's record, ``/v1/tasks/<task_id>``."""
    return f"{TASKS_PATH}/{task_id}"


def task_id_from_path(path: str) -> str | None:
    """Return the id segment of ``/v1/tasks/<id>``, or ``None`` if *path* is not a task path."""
    prefix = TASKS_PATH + "/"
    if not path.startswith(prefix):
        return None
    segment = path[len(prefix) :]
    return segment if segment and "/" not in segment else None


def join_path(base: str, *segments: str) -> str:
    """*base* followed by ``/``-separated *segments*, e.g. ``/l1/commands/<id>``.

    A segment is an identifier or a fixed word (letters, digits, ``.``, ``_`` and ``-``, not
    starting with a punctuation mark), so nothing needs percent-encoding.
    """
    for segment in segments:
        if not isinstance(segment, str) or SEGMENT_PATTERN.fullmatch(segment) is None:
            raise ValueError(f"{segment!r} is not a path segment")
    path = base.rstrip("/")
    return "/".join((path, *segments)) if segments else base


def path_segments(path: str, prefix: str) -> tuple[str, ...] | None:
    """The segments of *path* below *prefix* (which ends with ``/``), or ``None``.

    ``path_segments("/l1/commands/c1", "/l1/")`` is ``("commands", "c1")``. A path outside
    *prefix*, an empty segment (``//``, a trailing ``/``) or a segment that :func:`join_path`
    would refuse gives ``None``; the prefix itself gives ``()``.
    """
    if not prefix.endswith("/") or not path.startswith(prefix):
        return None
    rest = path[len(prefix) :]
    if not rest:
        return ()
    parts = tuple(rest.split("/"))
    if any(SEGMENT_PATTERN.fullmatch(part) is None for part in parts):
        return None
    return parts


def encode_json(document: Mapping[str, Any]) -> bytes:
    """Encode *document* as compact UTF-8 JSON; NaN and infinities are refused.

    A lone surrogate (which UTF-8 cannot represent, but which a JSON ``\\ud800`` escape can
    produce) is written back as the same ``\\uXXXX`` escape, so the result is still valid JSON.
    """
    text = json.dumps(document, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return text.encode("utf-8", errors="backslashreplace")


def decode_json_object(raw: bytes) -> dict[str, Any]:
    """Strictly decode a UTF-8 JSON object.

    Raises ``ValueError`` if the bytes are not UTF-8, not JSON, not an object at the top level,
    or contain duplicate keys, ``NaN`` or infinities.
    """
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("the body is not valid UTF-8") from exc
    try:
        document = json.loads(text, object_pairs_hook=_unique_keys, parse_constant=_no_constants)
    except json.JSONDecodeError as exc:
        raise ValueError(f"the body is not valid JSON ({exc.msg})") from exc
    except RecursionError as exc:
        raise ValueError("the body is nested too deeply") from exc
    if not isinstance(document, dict):
        raise ValueError("the body is not a JSON object")
    return document


def encode_base64(data: bytes) -> str:
    """Standard base64 with padding: how exact bytes (a decision document) travel in JSON."""
    return base64.b64encode(data).decode("ascii")


def decode_base64(text: object, what: str, *, limit: int | None = None) -> bytes:
    """Strictly decode :func:`encode_base64`'s form: one spelling per byte string.

    Raises ``ValueError`` for anything else (other alphabets, whitespace, missing padding,
    non-zero padding bits) and, with *limit*, for more than *limit* decoded bytes.
    """
    if not isinstance(text, str):
        raise ValueError(f"{what} must be a base64 string")
    if limit is not None and len(text) > 4 * ((limit + 2) // 3):
        raise ValueError(f"{what} is larger than {limit} bytes")
    try:
        data = base64.b64decode(text.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error):
        raise ValueError(f"{what} is not valid base64") from None
    if encode_base64(data) != text:
        raise ValueError(f"{what} is not in canonical base64")
    if limit is not None and len(data) > limit:
        raise ValueError(f"{what} is larger than {limit} bytes")
    return data


def http_base_url(text: str, what: str) -> str:
    """``http://host[:port]``, normalized, with no path, query, fragment or credentials."""
    if not isinstance(text, str):
        raise ValueError(f"{what} must be a string")
    parts = urlsplit(text.strip())
    try:
        parts.port  # noqa: B018 - raises ValueError for an invalid port
    except ValueError:
        raise ValueError(f"{what} {text!r} has an invalid port") from None
    if (
        parts.scheme != "http"
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
    ):
        raise ValueError(f"{what} must be http://host[:port] with no path or query, not {text!r}")
    return f"http://{parts.netloc}"


def parse_address(text: str, what: str) -> tuple[str, int]:
    """``host:port`` (an IPv6 host in brackets) as ``(host, port)``."""
    if not isinstance(text, str):
        raise ValueError(f"{what} must be a string")
    host, sep, port_text = text.strip().rpartition(":")
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if not sep or not host or not port_text.isdigit():
        raise ValueError(f"{what} must be host:port, not {text!r}")
    port = int(port_text)
    if not 1 <= port <= 65535:
        raise ValueError(f"{what} has an invalid port {port_text}")
    return host, port


def read_secret_file(path: Path, what: str) -> str:
    """The one line a secret file holds (a key, a credential), without its line ending.

    The file must be a regular file (not a symbolic link) owned by this process's user that no
    one else may read or write (mode ``0600`` or ``0400``); otherwise ``ValueError``.
    """
    flags = os.O_RDONLY | os.O_CLOEXEC | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise ValueError(f"{what} {path} does not exist") from None
    except OSError as exc:
        raise ValueError(f"{what} {path} cannot be opened ({exc.strerror})") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"{what} {path} is not a regular file")
        if info.st_uid != os.geteuid():
            raise ValueError(f"{what} {path} is not owned by this user")
        if info.st_mode & 0o077:
            raise ValueError(f"{what} {path} must be readable only by its owner (mode 0600)")
        chunks: list[bytes] = []
        size = 0
        while size <= MAX_SECRET_BYTES:
            chunk = os.read(fd, MAX_SECRET_BYTES + 1 - size)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
    finally:
        os.close(fd)
    data = b"".join(chunks)
    if len(data) > MAX_SECRET_BYTES:
        raise ValueError(f"{what} {path} is larger than {MAX_SECRET_BYTES} bytes")
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        raise ValueError(f"{what} {path} is not ASCII text") from None
    text = text.removesuffix("\n").removesuffix("\r")
    if not text or any(character.isspace() for character in text):
        raise ValueError(f"{what} {path} must hold one line without spaces")
    return text


def credential_texts(secret: bytes, held: str = "") -> tuple[str, ...]:
    """The texts of a key that a credential guard looks for (plan R2 section 6.7): *held*,
    the base64url text the key was read from, unpadded, and its bytes' own base64url form,
    unpadded (``secrets.token_urlsafe``'s), once each: they differ only when *held* sets
    the unused bits of its last character. ``""`` stands for no text read. Raises
    ``ValueError`` when *held* is not base64url text of *secret*."""
    own = base64.urlsafe_b64encode(secret).rstrip(b"=").decode("ascii")
    text = held.strip().rstrip("=")
    if not text or text == own:
        return (own,)
    if re.fullmatch(r"[A-Za-z0-9_-]+", text) is None:
        raise ValueError("the key's text is not base64url text")
    try:
        same = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)) == secret
    except (binascii.Error, ValueError):
        same = False
    if not same:
        raise ValueError("the key's text does not hold the key")
    return (text, own)


def verify_ssh_signature(
    data: bytes,
    signature: str,
    *,
    principal: str,
    namespace: str,
    allowed_signers: Path,
    verify_time: datetime,
    ssh_keygen: str,
    timeout: float = SSH_KEYGEN_TIMEOUT_SECONDS,
) -> str:
    """Verify an armored SSH signature over *data*; return the signing key's fingerprint.

    ``ssh-keygen -Y verify`` must find *principal* in *allowed_signers* for *namespace*, trusted
    as of *verify_time* (whole seconds, UTC): a key given ``valid-before`` later still verifies
    what it signed before. The signature reaches ssh-keygen on a pipe (``/dev/fd/N``), so
    nothing is written to disk; the child gets :data:`TOOL_ENVIRONMENT`. Raises
    :class:`SignatureError` when the signature does not verify or cannot be checked.
    """
    if not isinstance(signature, str):
        raise SignatureError("the signature must be text")
    armored = signature.encode("ascii", errors="replace")
    stripped = signature.strip()
    if (
        len(armored) > MAX_SIGNATURE_BYTES
        or not stripped.startswith(SSH_SIGNATURE_BEGIN)
        or not stripped.endswith(SSH_SIGNATURE_END)
        or not signature.isascii()
    ):
        raise SignatureError("the signature is not an armored SSH signature")
    if principal.startswith("-") or namespace.startswith("-"):
        raise SignatureError("the principal and the namespace cannot start with '-'")
    stamp = verify_time.astimezone(UTC).strftime("%Y%m%d%H%M%SZ")
    read_end, write_end = os.pipe()
    try:
        try:
            view = memoryview(armored)
            while view:
                view = view[os.write(write_end, view) :]
        finally:
            os.close(write_end)
        argv = [
            ssh_keygen,
            "-Y",
            "verify",
            "-f",
            str(allowed_signers),
            "-I",
            principal,
            "-n",
            namespace,
            "-s",
            f"/dev/fd/{read_end}",
            "-O",
            f"verify-time={stamp}",
        ]
        try:
            completed = subprocess.run(  # noqa: S603 - fixed program, no shell
                argv,
                input=data,
                capture_output=True,
                timeout=timeout,
                pass_fds=(read_end,),
                env=dict(TOOL_ENVIRONMENT),
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise SignatureError("ssh-keygen did not answer in time") from None
        except OSError as exc:
            raise SignatureError(f"ssh-keygen cannot be run ({exc.strerror})") from None
    finally:
        os.close(read_end)
    output = completed.stdout.decode("utf-8", errors="replace")
    match = _GOOD_SIGNATURE.search(output)
    if (
        completed.returncode == 0
        and match is not None
        and match.group("namespace") == namespace
        and match.group("principal") == principal
    ):
        return match.group("fingerprint")
    reasons = completed.stderr.decode("utf-8", errors="replace").replace("\r", "").splitlines()
    reason = next((line.strip() for line in reversed(reasons) if line.strip()), output.strip())
    raise SignatureError(f"the signature does not verify ({reason or 'no reason given'})")


def env_text(env: Mapping[str, str], name: str, default: str) -> str:
    """Return the stripped value of *name*, or *default* when it is unset or blank."""
    value = env.get(name, "").strip()
    return value or default


def env_int(env: Mapping[str, str], name: str, default: int) -> int:
    """Return *name* as an integer, or *default* when it is unset or blank."""
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer, not {raw!r}") from None


def env_float(env: Mapping[str, str], name: str, default: float | None) -> float | None:
    """Return *name* as a finite number, or *default* when it is unset or blank."""
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number, not {raw!r}") from None
    if not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number, not {raw!r}")
    return value


def env_flag(env: Mapping[str, str], name: str) -> bool:
    """``True`` when *name* is ``1``, ``true`` or ``yes``; ``False`` when unset, blank, ``0``,
    ``false`` or ``no``; ``ValueError`` for anything else."""
    raw = env.get(name, "").strip().lower()
    if raw in ("", "0", "false", "no"):
        return False
    if raw in ("1", "true", "yes"):
        return True
    raise ValueError(f"{name} must be 1 or 0, not {raw!r}")


def env_path(env: Mapping[str, str], name: str, default: Path | None) -> Path | None:
    """*name* as an absolute path (``~`` expanded), or *default* when it is unset or blank."""
    raw = env.get(name, "").strip()
    if not raw:
        return default
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise ValueError(f"{name} must be an absolute path, not {raw!r}")
    return path


def state_home(env: Mapping[str, str]) -> Path:
    """``$XDG_STATE_HOME`` when it is an absolute path, else ``~/.local/state``."""
    raw = env.get("XDG_STATE_HOME", "").strip()
    if raw and Path(raw).is_absolute():
        return Path(raw)
    return Path.home() / ".local" / "state"


def boot_clock_ns() -> int:
    """The boot clock in nanoseconds (``CLOCK_BOOTTIME``, which also counts suspended time): the
    ``boot_ns`` (b) every answer on a component link carries (D29)."""
    clock = getattr(time, "CLOCK_BOOTTIME", None)
    if clock is None:  # pragma: no cover - every component runs on Linux
        return time.monotonic_ns()
    return time.clock_gettime_ns(clock)


_SIOCGIFADDR = 0x8915


def interface_address(name: str) -> str | None:
    """The IPv4 address of network interface *name* (``eth0``: a sandbox's published ports
    reach it), or ``None`` if it has none."""
    request = struct.pack("256s", name.encode("ascii", errors="replace")[:15])
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            answer = fcntl.ioctl(sock.fileno(), _SIOCGIFADDR, request)
        except OSError:
            return None
    return socket.inet_ntoa(answer[20:24])


_PR_SET_DUMPABLE = 4


def make_non_dumpable() -> bool:
    """``prctl(PR_SET_DUMPABLE, 0)`` (D18): no core dump, and no process of the same user can
    read this process's memory or attach to it. ``False`` where the call is unavailable."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        return int(libc.prctl(_PR_SET_DUMPABLE, 0, 0, 0, 0)) == 0
    except (OSError, AttributeError):
        return False


# The Codex-side client's settings: a path, a URL and a thread hint, none of them a credential.
CODEX_SIDE_VARIABLES = frozenset(
    {"ORBITAL_BRIDGE_CREDENTIAL_PATH", "ORBITAL_BRIDGE_URL", "ORBITAL_CODEX_THREAD_ID"}
)


def child_environment(env: Mapping[str, str], *, keep: Iterable[str] = ()) -> dict[str, str]:
    """An explicit environment for a child process: *env* without any ``ORBITAL_`` variable
    except those *keep* names (D18: no ORBITAL credential reaches a child)."""
    kept = frozenset(keep)
    return {
        name: value
        for name, value in env.items()
        if not name.startswith("ORBITAL_") or name in kept
    }


class LockHeldError(Exception):
    """Another process holds the exclusive lock."""


class ExclusiveLock:
    """An exclusive ``flock`` on *path*, held for a component's lifetime (D8).

    A second launcher, relay or executor on the same state refuses to start. The lock ends
    with the process, however it ends, so a crash never leaves it stale; the file stays, and
    records the holder's pid for diagnosis.
    """

    def __init__(self, path: Path, what: str) -> None:
        self.path = path
        self.what = what
        self._fd: int | None = None

    @property
    def held(self) -> bool:
        return self._fd is not None

    def acquire(self) -> None:
        """Take the lock, or raise :class:`LockHeldError` at once if another process holds it."""
        if self._fd is not None:
            return
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            text = os.pread(fd, 32, 0).decode("ascii", errors="replace").strip()
            os.close(fd)
            holder = f" (pid {text})" if text.isdigit() else ""
            raise LockHeldError(
                f"another {self.what} holds {self.path}{holder}; only one may serve this state"
            ) from None
        except OSError:
            os.close(fd)
            raise
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()}\n".encode())
        self._fd = fd

    def release(self) -> None:
        """Release the lock (the file is kept)."""
        if self._fd is None:
            return
        fd, self._fd = self._fd, None
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    def __enter__(self) -> ExclusiveLock:
        self.acquire()
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.release()


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    document: dict[str, Any] = {}
    for key, value in pairs:
        if key in document:
            raise ValueError(f"duplicate key {key!r}")
        document[key] = value
    return document


def _no_constants(name: str) -> Any:
    raise ValueError(f"{name} is not allowed")
