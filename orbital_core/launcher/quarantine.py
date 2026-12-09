"""Quarantine (plan R1a 8.4; D31): what a closed attempt appended to an existing target's
transcript beyond its trusted head moves to a file the launcher owns, and the transcript is
left at that head.

The transcript belongs to ``claude-run``, which Claude Code runs as, so the launcher reaches it
through a short helper that runs as that user: the launcher's own interpreter, isolated
(``-I``), with the standard library only, which first empties its capability sets (the user
change keeps them otherwise) and opens the transcript without following a link. It works in two
steps, so nothing is lost if either fails:

1. ``tail``: it checks that the transcript's first ``bytes`` bytes still have the trusted
   head's digest and writes everything after them to its standard output. The launcher writes
   those bytes to ``<state>/quarantine/<session>-<dispatch>.jsonl`` (``0600``, created new) and
   syncs the file.
2. ``truncate``: it checks the head again and that the transcript is still exactly the head
   followed by the quarantined tail (its digest), then truncates the transcript to the head
   and syncs it.

A transcript whose head no longer has the trusted digest is left as it is: its history was
changed, not extended, so a later return is refused (``history_mismatch``). The quarantine is
kept as evidence, never resumed and never selected.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from orbital_core.bridges.models.utils import sha256_hex

MAX_TAIL_BYTES = 64 * 1024 * 1024
HELPER_TIMEOUT_SECONDS = 60.0
STEP_TAIL = "tail"
STEP_TRUNCATE = "truncate"

# The helper, run as the transcript's owner: argv is the step, the transcript, the head's size
# and digest, and for ``truncate`` the tail's size and digest. Exit 0 on success; otherwise
# one JSON line on standard error names the reason.
HELPER = r"""
import ctypes, hashlib, json, os, stat, sys

def fail(reason):
    sys.stderr.write(json.dumps({"reason": reason}) + "\n")
    sys.exit(3)

class Header(ctypes.Structure):
    _fields_ = (("version", ctypes.c_uint32), ("pid", ctypes.c_int))

class Data(ctypes.Structure):
    _fields_ = (("effective", ctypes.c_uint32), ("permitted", ctypes.c_uint32),
                ("inheritable", ctypes.c_uint32))

libc = ctypes.CDLL(None, use_errno=True)
# PR_CAP_AMBIENT (47), PR_CAP_AMBIENT_CLEAR_ALL (4); EINVAL where there is no ambient set.
if libc.prctl(47, 4, 0, 0, 0) != 0 and ctypes.get_errno() != 22:
    fail("capabilities")
# _LINUX_CAPABILITY_VERSION_3, every set empty.
if libc.capset(ctypes.byref(Header(0x20080522, 0)), (Data * 2)()) != 0:
    fail("capabilities")
step, path, size, digest = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
flags = os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
flags |= os.O_RDONLY if step == "tail" else os.O_RDWR
try:
    fd = os.open(path, flags)
except OSError as exc:
    fail("open: " + (exc.strerror or "failed"))
if not stat.S_ISREG(os.fstat(fd).st_mode):
    fail("not_regular")

def read(count):
    data = b""
    while len(data) < count:
        chunk = os.read(fd, min(1 << 20, count - len(data)))
        if not chunk:
            break
        data += chunk
    return data

head = read(size)
if len(head) != size or hashlib.sha256(head).hexdigest() != digest:
    fail("head_changed")
if step == "tail":
    limit = int(sys.argv[5])
    tail = read(limit + 1)
    if len(tail) > limit:
        fail("tail_too_large")
    sys.stdout.buffer.write(tail)
    sys.stdout.buffer.flush()
    sys.exit(0)
expected, expected_sha256 = int(sys.argv[5]), sys.argv[6]
tail = read(expected + 1)
if len(tail) != expected or hashlib.sha256(tail).hexdigest() != expected_sha256:
    fail("tail_changed")
os.ftruncate(fd, size)
os.fsync(fd)
sys.exit(0)
"""


@dataclass(frozen=True, slots=True)
class RunAs:
    """Whom the helper runs as: the transcript's owner (``claude-run``)."""

    uid: int
    gid: int


class QuarantineError(Exception):
    """The tail could not be moved aside; the transcript is left as it is."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def quarantine_tail(
    transcript: Path,
    *,
    head_bytes: int,
    head_sha256: str,
    directory: Path,
    name: str,
    run_as: RunAs,
    python: str = sys.executable,
) -> dict[str, Any]:
    """Move what *transcript* holds beyond its trusted head (its first *head_bytes* bytes,
    with digest *head_sha256*) to ``<directory>/<name>.jsonl`` and leave the transcript at the
    head. Returns the record of what was done; raises :class:`QuarantineError` otherwise."""
    tail = _helper(
        python, run_as, [STEP_TAIL, str(transcript), str(head_bytes), head_sha256], MAX_TAIL_BYTES
    )
    record: dict[str, Any] = {
        "transcript": transcript.name,
        "head_bytes": head_bytes,
        "head_sha256": head_sha256,
        "tail_bytes": len(tail),
        "tail_sha256": sha256_hex(tail),
        "quarantine": None,
    }
    if not tail:
        return record
    target = _new_file(directory, name, tail)
    record["quarantine"] = target.name
    _helper(
        python,
        run_as,
        [
            STEP_TRUNCATE,
            str(transcript),
            str(head_bytes),
            head_sha256,
            str(len(tail)),
            record["tail_sha256"],
        ],
        0,
    )
    return record


def _helper(python: str, run_as: RunAs, arguments: list[str], limit: int) -> bytes:
    argv = [python, "-I", "-c", HELPER, *arguments]
    if arguments[0] == STEP_TAIL:
        argv.append(str(limit))
    switch: dict[str, Any] = {}
    if run_as.uid != os.geteuid():
        switch = {"user": run_as.uid, "group": run_as.gid, "extra_groups": []}
    try:
        done = subprocess.run(  # noqa: S603 - the launcher's own interpreter and helper
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=HELPER_TIMEOUT_SECONDS,
            check=False,
            env={"LANG": "C.UTF-8"},
            cwd="/",
            **switch,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise QuarantineError(f"helper: {exc}") from None
    if done.returncode != 0:
        raise QuarantineError(_reason(bytes(done.stderr), done.returncode))
    return bytes(done.stdout)


def _reason(stderr: bytes, code: int) -> str:
    for line in reversed(stderr.decode("utf-8", errors="replace").splitlines()):
        with contextlib.suppress(ValueError):
            document = json.loads(line)
            if isinstance(document, dict) and isinstance(document.get("reason"), str):
                return str(document["reason"])
    return f"helper_exit_{code}"


def _new_file(directory: Path, name: str, data: bytes) -> Path:
    """Write *data* to a new file ``<name>.jsonl`` (or ``<name>-<n>.jsonl``) in *directory*,
    mode ``0600``, synced."""
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    for attempt in range(1, 100):
        target = directory / (f"{name}.jsonl" if attempt == 1 else f"{name}-{attempt}.jsonl")
        try:
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
        except FileExistsError:
            continue
        try:
            view = memoryview(data)
            while view:
                written = os.write(fd, view)
                view = view[written:]
            os.fsync(fd)
        finally:
            os.close(fd)
        return target
    raise QuarantineError("no quarantine file name is free")


def digest_of(data: bytes) -> str:
    """SHA-256 of *data* (the helper's own check, shared for tests)."""
    return hashlib.sha256(data).hexdigest()
