"""Helpers of the executor's server components: its release and service names, its time bound,
its tokens, its view of the worker profile, and R1's health document (plan R1a 5.3, 6.6, 7.4,
D25, D29).

The time bound is the launcher's rule (section 6.6) kept here a second time: nothing in an
agent sandbox imports the launcher (section 9).
"""

from __future__ import annotations

import grp
import hashlib
import os
import pwd
import re
import stat
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from orbital_core.bridges.auth.utils import PROTOCOL_VERSION
from orbital_core.bridges.models.time_bound import (
    KEPT_MEASUREMENTS,
    BoundedInstant,
    ExchangeMeasurement,
    TimeBound,
)
from orbital_core.bridges.utils import SERVICE_NAME

RELEASE = "R1a"
EXECUTOR_SERVICE = "orbital-executor"
# A step of the wall clock, or the boot and monotonic clocks diverging, by more than this
# between two samples invalidates the time bound (section 6.6).
DISCONTINUITY_NS = 25_000_000
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{32,128}")

# What the worker profile (S-LW, D25) rules out for the tool user, as far as the executor can
# see it: privileged groups, the Docker socket, a scheduler, a systemd user manager.
PRIVILEGED_GROUPS = frozenset({"root", "sudo", "wheel", "admin", "docker"})
DOCKER_SOCKETS = (Path("/run/docker.sock"), Path("/var/run/docker.sock"))
SCHEDULERS = ("crontab", "at", "batch")
PROGRAM_DIRS = (
    Path("/usr/local/sbin"),
    Path("/usr/local/bin"),
    Path("/usr/sbin"),
    Path("/usr/bin"),
    Path("/sbin"),
    Path("/bin"),
)
LINGER_DIR = Path("/var/lib/systemd/linger")
USER_RUNTIME_DIR = Path("/run/user")


def health_document() -> dict[str, str]:
    """The body of ``GET /v1/health``."""
    return {"service": SERVICE_NAME, "protocol_version": PROTOCOL_VERSION}


# --- the time bound (section 6.6, D29) ---------------------------------------------------------


class SharedTimeBound:
    """The executor's time bound as its threads share it: every read and change holds one
    lock. A measurement the kept ones contradict (beyond what epsilon and the drift allow) is
    judged by the host's own order: a newer one means the host's clock moved, and replaces the
    bound; an older one is stale, from before the move, and is dropped."""

    def __init__(self, drift_ppm: int) -> None:
        self._bound = TimeBound(drift_ppm=drift_ppm)
        self._kept: deque[ExchangeMeasurement] = deque(maxlen=KEPT_MEASUREMENTS)
        self._fresh_from_ns = 0
        self._lock = threading.Lock()

    @property
    def drift_ppm(self) -> int:
        return self._bound.drift_ppm

    def observe(self, measurement: ExchangeMeasurement) -> tuple[bool, str | None, int]:
        """Keep *measurement* if it is valid and not stale; returns whether it was kept, and
        the contradiction it showed (``time_basis_stepped`` forward, ``time_basis_diverged``
        backward, ``time_measurement_stale``) with its size in nanoseconds. A measurement made
        before the last discontinuity (:meth:`invalidate`) is never kept: only a fresh
        exchange restores the bound."""
        with self._lock:
            if not measurement.is_valid or measurement.boot_ns < self._fresh_from_ns:
                return False, None, 0
            drift = self._bound.drift_ppm
            cause: str | None = None
            size = 0
            for kept in self._kept:
                at = max(measurement.boot_ns, kept.boot_ns)
                ahead = measurement.lower_ns(at, drift) - kept.upper_ns(at, drift)
                behind = kept.lower_ns(at, drift) - measurement.upper_ns(at, drift)
                if ahead <= 0 and behind <= 0:
                    continue
                if measurement.host_sent_ns <= kept.host_sent_ns:
                    return False, "time_measurement_stale", max(ahead, behind)
                if ahead > 0:
                    cause = "time_basis_stepped"
                elif cause is None:
                    cause = "time_basis_diverged"
                size = max(size, ahead, behind)
            if cause is not None:
                self._kept.clear()
                self._bound.invalidate()
            self._kept.append(measurement)
            self._bound.add(measurement)
            return True, cause, size

    def invalidate(self, boot_ns: int | None = None) -> None:
        """Drop the bound. With *boot_ns*, a discontinuity seen at that boot time (a wall-clock
        step, the boot and monotonic clocks diverging): measurements made before it no longer
        count, since the boot clock may not have counted what the step shows (section 6.6)."""
        with self._lock:
            self._kept.clear()
            self._bound.invalidate()
            if boot_ns is not None:
                self._fresh_from_ns = max(self._fresh_from_ns, boot_ns)

    def available(self, boot_now_ns: int) -> bool:
        with self._lock:
            return self._bound.available(boot_now_ns)

    def instant(self, boot_now_ns: int) -> BoundedInstant | None:
        with self._lock:
            return self._bound.instant(boot_now_ns)

    def reached(self, deadline_ns: int, boot_now_ns: int, margin_ns: int) -> bool | None:
        with self._lock:
            return self._bound.reached(deadline_ns, boot_now_ns, margin_ns)

    def seconds_left(self, deadline_ns: int, boot_now_ns: int, margin_ns: int) -> float | None:
        with self._lock:
            return self._bound.seconds_left(deadline_ns, boot_now_ns, margin_ns)


def clock_sample() -> tuple[int, int, int]:
    """The wall, monotonic and boot clocks, read together (nanoseconds)."""
    return (
        time.clock_gettime_ns(time.CLOCK_REALTIME),
        time.clock_gettime_ns(time.CLOCK_MONOTONIC),
        time.clock_gettime_ns(time.CLOCK_BOOTTIME),
    )


def discontinuity(
    previous: tuple[int, int, int], sample: tuple[int, int, int]
) -> tuple[str, int] | None:
    """``(kind, delta_ns)`` when the wall clock stepped (``wall_clock_step``) or the boot and
    monotonic clocks diverged (``clocks_diverged``) between two samples, else ``None``."""
    wall = (sample[0] - previous[0]) - (sample[2] - previous[2])
    suspended = (sample[2] - previous[2]) - (sample[1] - previous[1])
    if abs(wall) > DISCONTINUITY_NS:
        return "wall_clock_step", wall
    if abs(suspended) > DISCONTINUITY_NS:
        return "clocks_diverged", suspended
    return None


# --- tokens -------------------------------------------------------------------------------------


def token_sha256(token: str) -> str:
    """The digest the host sends for a dispatch's exec or control token."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def bearer_token(header: str | None) -> str | None:
    """The token of an ``Authorization: Bearer <token>`` header, or ``None``."""
    if header is None:
        return None
    scheme, _, value = header.strip().partition(" ")
    value = value.strip()
    if scheme.lower() != "bearer" or not TOKEN_PATTERN.fullmatch(value):
        return None
    return value


# --- the worker profile (S-LW, D25) -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ProfileReport:
    """What the executor can see of the protected worker profile; S-LW verifies the rest."""

    problems: tuple[str, ...]
    facts: dict[str, Any] = field(default_factory=dict)

    @property
    def holds(self) -> bool:
        return not self.problems

    def to_dict(self) -> dict[str, Any]:
        return {"holds": self.holds, "problems": list(self.problems), "facts": self.facts}


def profile_report(
    *, exec_user: str, tool_user: str, cgroup: Path | None, uid: int | None = None
) -> ProfileReport:
    """Check the profile section 5.3 describes (``serve --check``, section 5.7): the executor
    runs as *exec_user* and owns its delegated *cgroup*; the tool user exists, is neither root
    nor the executor, is in no privileged group, cannot use the Docker socket, finds no
    scheduler and has no systemd user manager."""
    own = os.geteuid() if uid is None else uid
    problems: list[str] = []
    facts: dict[str, Any] = {"uid": own, "user": _user_name(own)}
    if facts["user"] != exec_user:
        problems.append(f"the executor runs as {facts['user'] or own}, not {exec_user}")
    try:
        tool = pwd.getpwnam(tool_user)
    except KeyError:
        problems.append(f"the tool user {tool_user} does not exist")
        tool = None
    groups: list[int] = []
    if tool is not None:
        groups = os.getgrouplist(tool_user, tool.pw_gid)
        names = sorted({_group_name(gid) for gid in groups})
        facts["tool_uid"] = tool.pw_uid
        facts["tool_groups"] = names
        if tool.pw_uid == 0:
            problems.append("the tool user is root")
        if tool.pw_uid == own:
            problems.append("the tool user is the executor's own user")
        privileged = set(names) & PRIVILEGED_GROUPS
        if 0 in groups:
            privileged.add("root")
        if privileged:
            problems.append(f"the tool user is in the groups {', '.join(sorted(privileged))}")
        problems.extend(_tool_reach(tool, groups))
    if cgroup is None:
        problems.append("no cgroup is delegated to the executor (ORBITAL_EXECUTOR_CGROUP)")
    else:
        facts["cgroup"] = str(cgroup)
        try:
            info = cgroup.stat()
        except OSError as exc:
            problems.append(f"the cgroup {cgroup} cannot be read ({exc.strerror or exc})")
        else:
            if info.st_uid != own:
                problems.append(f"the cgroup {cgroup} is not the executor's")
            if tool is not None and _may(info, tool.pw_uid, groups, write=True):
                problems.append(f"the tool user may write the cgroup {cgroup}")
    return ProfileReport(tuple(problems), facts)


def _tool_reach(tool: pwd.struct_passwd, groups: list[int]) -> list[str]:
    problems = []
    for path in DOCKER_SOCKETS:
        info = _stat(path)
        if info is not None and _may(info, tool.pw_uid, groups, write=True):
            problems.append(f"the tool user may use the Docker socket {path}")
    for path in (directory / name for directory in PROGRAM_DIRS for name in SCHEDULERS):
        info = _stat(path)
        if (
            info is not None
            and stat.S_ISREG(info.st_mode)
            and _may(info, tool.pw_uid, groups, execute=True)
        ):
            problems.append(f"the tool user finds a scheduler: {path}")
    manager = USER_RUNTIME_DIR / str(tool.pw_uid) / "systemd"
    if (LINGER_DIR / tool.pw_name).exists() or manager.exists():
        problems.append("the tool user has a systemd user manager (or lingers)")
    return problems


def _stat(path: Path) -> os.stat_result | None:
    try:
        return path.stat()
    except OSError:
        return None


def _may(
    info: os.stat_result,
    uid: int,
    groups: list[int],
    *,
    write: bool = False,
    execute: bool = False,
) -> bool:
    """Whether *uid* (with *groups*) gets the asked permission on a file by its mode bits."""
    if uid == 0:
        return True
    if info.st_uid == uid:
        bits = (stat.S_IWUSR if write else 0) | (stat.S_IXUSR if execute else 0)
    elif info.st_gid in groups:
        bits = (stat.S_IWGRP if write else 0) | (stat.S_IXGRP if execute else 0)
    else:
        bits = (stat.S_IWOTH if write else 0) | (stat.S_IXOTH if execute else 0)
    return bits != 0 and info.st_mode & bits == bits


def _user_name(uid: int) -> str | None:
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return None


def _group_name(gid: int) -> str:
    try:
        return grp.getgrgid(gid).gr_name
    except KeyError:
        return str(gid)
