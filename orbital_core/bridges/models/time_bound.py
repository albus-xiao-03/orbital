"""A component's conservative bound on the host's clock (R1a section 6.6, D29)."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.utils import read_int, require_exact_keys, require_object

NS_PER_SECOND = 1_000_000_000
DEFAULT_DRIFT_PPM = 100
DEFAULT_FREEZE_MARGIN_NS = NS_PER_SECOND
MAX_ROUND_TRIP_NS = 5 * NS_PER_SECOND
KEPT_MEASUREMENTS = 16
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def to_unix_ns(moment: datetime) -> int:
    """*moment* (aware) as integer nanoseconds since the Unix epoch, exactly."""
    if moment.utcoffset() is None:
        raise ValueError("the time must be aware")
    delta = moment - EPOCH
    return (delta.days * 86_400 + delta.seconds) * NS_PER_SECOND + delta.microseconds * 1000


def from_unix_ns(value: int) -> datetime:
    """Integer nanoseconds since the Unix epoch as a UTC ``datetime`` (microsecond precision,
    rounded towards the epoch's past, so a bound never moves later)."""
    return EPOCH + timedelta(microseconds=value // 1000)


@dataclass(frozen=True, slots=True)
class ExchangeMeasurement:
    """One exchange the host measured on its authenticated link to the component.

    The host read its clock at ``host_sent_ns`` (h1), sent a command, lease or hello, and
    read ``host_received_ns`` (h2) when the answer arrived; the answer was made at the
    component's boot-clock time ``boot_ns`` (b, ``CLOCK_BOOTTIME``). ``error_bound_ns`` is
    the host clock's error bound ε. All host times are UTC Unix nanoseconds.
    """

    boot_ns: int
    host_sent_ns: int
    host_received_ns: int
    error_bound_ns: int

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"boot_ns", "host_sent_ns", "host_received_ns", "error_bound_ns"}
    )

    def __post_init__(self) -> None:
        for name in ("boot_ns", "host_sent_ns", "host_received_ns", "error_bound_ns"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be an integer of at least 0")

    @property
    def round_trip_ns(self) -> int:
        """h2 - h1."""
        return self.host_received_ns - self.host_sent_ns

    @property
    def is_valid(self) -> bool:
        """``False`` for a measurement that establishes no bound: h2 before h1, or a round
        trip over 5 s (section 6.6)."""
        return 0 <= self.round_trip_ns <= MAX_ROUND_TRIP_NS

    def upper_ns(self, boot_now_ns: int, drift_ppm: int) -> int:
        """U(t) = h2 + ε + (t - b)(1 + rho), rounded up: never below the host's clock."""
        elapsed = boot_now_ns - self.boot_ns
        if elapsed < 0:
            raise ValueError("the boot clock is behind the measurement")
        drift = -(-elapsed * drift_ppm // 1_000_000)  # ceiling
        return self.host_received_ns + self.error_bound_ns + elapsed + drift

    def lower_ns(self, boot_now_ns: int, drift_ppm: int) -> int:
        """L(t) = h1 - ε + (t - b)(1 - rho), rounded down: never above the host's clock."""
        elapsed = boot_now_ns - self.boot_ns
        if elapsed < 0:
            raise ValueError("the boot clock is behind the measurement")
        drift = -(-elapsed * drift_ppm // 1_000_000)
        return self.host_sent_ns - self.error_bound_ns + elapsed - drift

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "boot_ns": self.boot_ns,
            "host_sent_ns": self.host_sent_ns,
            "host_received_ns": self.host_received_ns,
            "error_bound_ns": self.error_bound_ns,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "measurement"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            read_int(document, "boot_ns", what),
            read_int(document, "host_sent_ns", what),
            read_int(document, "host_received_ns", what),
            read_int(document, "error_bound_ns", what),
        )


@dataclass(frozen=True, slots=True)
class BoundedInstant:
    """A recorded point with its bounds [L, U] on the host's clock (the six recorded points)."""

    lower_ns: int
    upper_ns: int

    KEYS: ClassVar[frozenset[str]] = frozenset({"lower_ns", "upper_ns"})

    def __post_init__(self) -> None:
        if isinstance(self.lower_ns, bool) or not isinstance(self.lower_ns, int):
            raise ValueError("lower_ns must be an integer")
        if isinstance(self.upper_ns, bool) or not isinstance(self.upper_ns, int):
            raise ValueError("upper_ns must be an integer")
        if self.lower_ns > self.upper_ns:
            raise ValueError("a bounded instant's lower bound exceeds its upper bound")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"lower_ns": self.lower_ns, "upper_ns": self.upper_ns}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "instant"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(read_int(document, "lower_ns", what), read_int(document, "upper_ns", what))


class TimeBound:
    """The bound an enforcement point keeps from the host's measured exchanges.

    It uses its tightest valid measurement: the least upper bound and the greatest lower
    bound any kept measurement gives. With none (none since start, every one over 5 s, or
    all invalidated by a discontinuity), no bound exists and nothing may start
    (``time_bound_unavailable``). U never runs slow: it may fire early by at most the round
    trip plus 2ε plus drift, never late.
    """

    def __init__(self, *, drift_ppm: int = DEFAULT_DRIFT_PPM) -> None:
        if isinstance(drift_ppm, bool) or not isinstance(drift_ppm, int) or drift_ppm < 0:
            raise ValueError("drift_ppm must be an integer of at least 0")
        self._drift_ppm = drift_ppm
        self._measurements: deque[ExchangeMeasurement] = deque(maxlen=KEPT_MEASUREMENTS)

    @property
    def drift_ppm(self) -> int:
        """rho in parts per million."""
        return self._drift_ppm

    def add(self, measurement: ExchangeMeasurement) -> bool:
        """Keep *measurement* if it is valid; return whether it was kept."""
        if not measurement.is_valid:
            return False
        self._measurements.append(measurement)
        return True

    def extend(self, measurements: Iterable[ExchangeMeasurement]) -> None:
        """:meth:`add` each of *measurements*."""
        for measurement in measurements:
            self.add(measurement)

    def invalidate(self) -> None:
        """Drop every measurement: a wall-clock step or diverging clocks was seen."""
        self._measurements.clear()

    def available(self, boot_now_ns: int) -> bool:
        """``True`` if a bound exists at local boot time *boot_now_ns*."""
        return any(item.boot_ns <= boot_now_ns for item in self._measurements)

    def upper_ns(self, boot_now_ns: int) -> int | None:
        """U(t): the host's clock is at most this, or ``None`` without a bound."""
        values = [
            item.upper_ns(boot_now_ns, self._drift_ppm)
            for item in self._measurements
            if item.boot_ns <= boot_now_ns
        ]
        return min(values) if values else None

    def lower_ns(self, boot_now_ns: int) -> int | None:
        """L(t): the host's clock is at least this, or ``None`` without a bound."""
        values = [
            item.lower_ns(boot_now_ns, self._drift_ppm)
            for item in self._measurements
            if item.boot_ns <= boot_now_ns
        ]
        return max(values) if values else None

    def instant(self, boot_now_ns: int) -> BoundedInstant | None:
        """[L(t), U(t)], or ``None`` without a bound."""
        lower, upper = self.lower_ns(boot_now_ns), self.upper_ns(boot_now_ns)
        if lower is None or upper is None:
            return None
        return BoundedInstant(min(lower, upper), upper)

    def reached(self, deadline_ns: int, boot_now_ns: int, margin_ns: int) -> bool | None:
        """``True`` once U(t) has reached the deadline minus the margin m, ``None`` without a
        bound (the caller then freezes or refuses, never waits on its own clock)."""
        upper = self.upper_ns(boot_now_ns)
        if upper is None:
            return None
        return upper >= deadline_ns - margin_ns

    def seconds_left(self, deadline_ns: int, boot_now_ns: int, margin_ns: int) -> float | None:
        """Seconds until U(t) reaches the deadline minus m at the drift-adjusted rate, or
        ``None`` without a bound. Zero or less means act now."""
        upper = self.upper_ns(boot_now_ns)
        if upper is None:
            return None
        remaining = deadline_ns - margin_ns - upper
        return remaining / NS_PER_SECOND / (1 + self._drift_ppm / 1_000_000)
