"""Offline test oracle for scrap-ground/1. No XML input from peers or dispatch."""

import json
import re
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
EPOCH = date(1970, 1, 1)
NS = 10**9


def instant(day, clock, fraction):
    h, m, s = map(int, clock.split(":"))
    if h >= 24 or m >= 60 or s >= 60:
        raise ValueError("invalid")
    seconds = (day - EPOCH).days * 86400 + h * 3600 + m * 60 + s
    return seconds * NS + int(fraction.ljust(9, "0"))


def code_b(value):
    match = re.fullmatch(
        r"(\d{4})-(\d{3})T(\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?Z", value, re.ASCII
    )
    if not match:
        raise ValueError("invalid")
    year, ordinal, clock, frac = match.groups("")
    day = date(int(year), 1, 1) + timedelta(days=int(ordinal) - 1)
    if day.year != int(year):
        raise ValueError("invalid")
    return instant(day, clock, frac)


def mps(value, digits):
    match = re.fullmatch(r"(\d{4}-\d\d-\d\d)T(\d\d:\d\d:\d\d)\.(\d+)", value, re.ASCII)
    if not match or len(match[3]) != digits:
        raise ValueError("invalid")
    return instant(date.fromisoformat(match[1]), match[2], match[3])


def render(ns, digits=None):
    days, within_day = divmod(ns, 86400 * NS)
    day = EPOCH + timedelta(days=days)
    secs, frac = divmod(within_day, NS)
    clock = f"T{secs // 3600:02}:{secs // 60 % 60:02}:{secs % 60:02}"
    suffix = f".{frac:09}"
    if digits is None:
        return day.strftime("%Y-%j") + clock + suffix.rstrip("0").rstrip(".") + "Z"
    if digits not in (3, 9) or frac % (10 ** (9 - digits)):
        raise ValueError("precision")
    return day.isoformat() + clock + suffix[: digits + 1]


def sample(row, start, end, default):
    if row.get("default", default) != "UTC" or row.get("timeSystem", "UTC") != "UTC":
        return "system"
    now = code_b(row["code_b"])
    digits = row.get("digits", 3)
    encoded = render(now, digits)
    error = row["error_ns"]
    if type(error) is not int or error < 0:
        return "hold"
    if encoded != row["mps"] or mps(encoded, digits) != now:
        raise AssertionError(row)
    if now + error < start or now - error >= end:
        return "outside"
    return "inside" if start <= now - error and now + error < end else "hold"


def window(row, start, end):
    lower, upper = map(code_b, row["track"])
    exact = max(start, lower), min(end, upper)
    a, b = map(code_b, row["proposal"]) if "proposal" in row else exact
    if not exact[0] <= a < b <= exact[1]:
        return "hold"
    return [render(a), render(b)]


def check_exchange(plan):
    """Model the ICD test agreement after transport authentication and XSD checks."""
    agreement = json.loads((HERE / "exchange.json").read_text())
    steps = agreement.pop("steps")
    identity = plan.find("planFileBody/identity")
    assert agreement["plan"] == [
        identity.findtext("domainList/domain"),
        identity.findtext("key"),
        int(identity.findtext("version")),
    ]
    assert plan.findtext("planFileBody/status") == "RELEASED"
    payload = (HERE / "plan.xml").read_bytes()
    recorded = {}
    for changes, expected in steps:
        event = dict(agreement, exchange_id="first", sequence=1, authenticated=True)
        event.update(changes)
        key = event["exchange_id"]
        data = payload + (b" " if event.get("changed_bytes") else b"")
        descriptor = event["sequence"], sha256(data).digest()
        if (
            event["authenticated"] is not True
            or type(event["sequence"]) is not int
            or any(event[k] != v for k, v in agreement.items())
        ):
            result = "reject"
        elif key in recorded:
            result = "repeat-ack" if recorded[key] == descriptor else "conflict"
        elif event["sequence"] != len(recorded) + 1:
            result = "hold"
        else:
            recorded[key] = descriptor
            result = "record-plan"
        if result != expected:
            raise AssertionError((changes, result, expected))


def main():
    data = json.loads((HERE / "cases.json").read_text())
    start, end = (second * NS for second in data["grant_seconds"])
    # Only read the trusted, checked-in example. Peer XML handling belongs to #22.
    plan = ElementTree.parse(HERE / "plan.xml").getroot()
    check_exchange(plan)
    info = plan.find("planFileBody/information")
    if (
        info is None
        or info.find("timeSystem") is not None
        or data["defaultTimeSystem"] != "UTC"
    ):
        raise AssertionError("expected a plan using the agreed UTC default")
    for value, pair, field in zip(
        (start, end), data["bounds"], ("validityStart", "validityEnd"), strict=True
    ):
        if [render(value), render(value, 3)] != pair or info.findtext(field) != pair[1]:
            raise AssertionError(pair)
    for row in data["samples"]:
        try:
            got = sample(row, start, end, data["defaultTimeSystem"])
        except ValueError as exc:
            got = str(exc)
        if got != row["expect"]:
            raise AssertionError((row["case"], got, row["expect"]))
    for row in data["windows"]:
        got = window(row, start, end)
        if got != row["expect"]:
            raise AssertionError((row["case"], got, row["expect"]))
    print(
        f"PASS: {len(data['samples'])} samples, {len(data['windows'])} windows, UTC plan bounds"
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O to enable checks")
    main()
