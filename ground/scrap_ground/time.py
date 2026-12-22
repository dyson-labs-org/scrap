"""UTC only. Distances and half-open interval bounds are exact integer nanoseconds."""

import re
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum

from .model import Code, GroundError

NS = 1_000_000_000
EPOCH = date(1970, 1, 1)


def require_utc(default: str | None, explicit: str | None = None) -> None:
    if default != "UTC" or explicit not in (None, "UTC"):
        raise GroundError(
            Code.SYSTEM, "require configured UTC and no conflicting override"
        )


def _calendar(ns: int) -> tuple[date, str, str]:
    if type(ns) is not int:
        raise GroundError(Code.TIME, "expected integer nanoseconds")
    days, rest = divmod(ns, 86400 * NS)
    try:
        day = EPOCH + timedelta(days=days)
    except OverflowError as exc:
        raise GroundError(Code.TIME, "calendar range") from exc
    second, fraction = divmod(rest, NS)
    return (
        day,
        f"T{second // 3600:02}:{second // 60 % 60:02}:{second % 60:02}",
        f"{fraction:09}",
    )


def code_b(ns: int) -> str:
    day, clock, fraction = _calendar(ns)
    ordinal = day.timetuple().tm_yday
    suffix = ("." + fraction).rstrip("0").rstrip(".")
    return f"{day.year:04}-{ordinal:03}{clock}{suffix}Z"


def mps(ns: int, default: str, digits: int = 3, explicit: str | None = None) -> str:
    require_utc(default, explicit)
    day, clock, fraction = _calendar(ns)
    if type(digits) is not int or digits not in (3, 9) or ns % 10 ** (9 - digits):
        raise GroundError(Code.PRECISION, "cannot represent exact MAL time")
    return day.isoformat() + clock + "." + fraction[:digits]


@dataclass(frozen=True)
class Instant:
    original: str
    source: str
    ns: int
    error_ns: int | None

    def __post_init__(self):
        if (
            not isinstance(self.source, str)
            or not self.source.strip()
            or type(self.ns) is not int
        ):
            raise GroundError(Code.TIME, "missing source or invalid instant")
        if self.error_ns is not None and (
            type(self.error_ns) is not int or self.error_ns < 0
        ):
            raise GroundError(Code.HOLD, "invalid uncertainty")


def _parse(
    value: str, source: str, error_ns: int | None, digits: int | None
) -> Instant:
    pattern = (
        r"(\d{4}-\d{3})T(\d\d):(\d\d):(\d\d)(?:\.(\d{1,9}))?Z"
        if digits is None
        else r"(\d{4}-\d\d-\d\d)T(\d\d):(\d\d):(\d\d)\.(\d{3}|\d{9})"
    )
    match = re.fullmatch(pattern, value, re.ASCII) if isinstance(value, str) else None
    if not match:
        raise GroundError(Code.TIME, "time syntax")
    calendar, hh, mm, ss, fraction = match.groups("")
    if int(hh) > 23 or int(mm) > 59 or int(ss) > 59:
        raise GroundError(Code.TIME, "invalid clock or unresolved leap second")
    try:
        if digits is None:
            year, ordinal = map(int, calendar.split("-"))
            day = date(year, 1, 1) + timedelta(days=ordinal - 1)
            if day.year != year:
                raise ValueError
        else:
            day = date.fromisoformat(calendar)
            if len(fraction) != digits:
                raise ValueError
    except (ValueError, OverflowError) as exc:
        raise GroundError(Code.TIME, "calendar or fractional precision") from exc
    seconds = (day - EPOCH).days * 86400 + int(hh) * 3600 + int(mm) * 60 + int(ss)
    return Instant(value, source, seconds * NS + int(fraction.ljust(9, "0")), error_ns)


def parse_code_b(value: str, source: str, error_ns: int | None) -> Instant:
    return _parse(value, source, error_ns, None)


def parse_mps(
    value: str,
    source: str,
    error_ns: int | None,
    default: str,
    digits: int = 3,
    explicit: str | None = None,
) -> Instant:
    require_utc(default, explicit)
    if type(digits) is not int or digits not in (3, 9):
        raise GroundError(Code.PRECISION, "unsupported MAL time precision")
    return _parse(value, source, error_ns, digits)


class Position(StrEnum):
    OUTSIDE = "outside"
    HOLD = "hold"
    INSIDE = "inside"


@dataclass(frozen=True)
class Interval:
    start: int
    end: int

    def __post_init__(self):
        if (
            type(self.start) is not int
            or type(self.end) is not int
            or self.start >= self.end
        ):
            raise GroundError(Code.HOLD, "invalid or empty interval")

    @classmethod
    def grant_seconds(cls, start: int, deadline: int) -> "Interval":
        if type(start) is not int or type(deadline) is not int or start < 0:
            raise GroundError(Code.HOLD, "expected whole nonnegative grant seconds")
        return cls(start * NS, deadline * NS)

    @classmethod
    def track(cls, start: Instant, end: Instant) -> "Interval":
        if start.error_ns is None or end.error_ns is None:
            raise GroundError(Code.HOLD, "uncertain track")
        return cls(start.ns + start.error_ns, end.ns - end.error_ns)

    def intersect(
        self, track: "Interval", proposal: "Interval | None" = None
    ) -> "Interval":
        exact = Interval(max(self.start, track.start), min(self.end, track.end))
        if proposal is None:
            return exact
        if proposal.start < exact.start or proposal.end > exact.end:
            raise GroundError(Code.HOLD, "proposal widens intersection")
        return proposal

    def position(self, now: Instant) -> Position:
        """Time comparison only. Include clock and dispatch uncertainty in the input."""
        if now.error_ns is None:
            return Position.HOLD
        low, high = now.ns - now.error_ns, now.ns + now.error_ns
        if high < self.start or low >= self.end:
            return Position.OUTSIDE
        if self.start <= low and high < self.end:
            return Position.INSIDE
        return Position.HOLD
