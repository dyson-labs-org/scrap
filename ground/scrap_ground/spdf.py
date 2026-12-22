"""Offline 902.4-B-1 allocation snapshots. No dispatch or payment decisions."""

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256

from .model import AuthenticatedSource, Code, Family, GroundError, Scope, Validated
from .time import Instant, Interval, parse_code_b
from .xml import CSSM, Validator, _parse

_NS = f"{{{CSSM}}}"
# Authenticated scope, provider, resolved spacecraft, exact serviceReqID.
RequestKey = tuple[Scope, str, str, str]
# CSSM attribute name and exact reference, e.g. ("trajectoryRef", "orbit-4").
Reference = tuple[str, str]


class Relationship(StrEnum):
    SINGLE = "single"
    COMPLEMENTARY = "complementary"
    BACKUP = "backup"


@dataclass(frozen=True)
class Package:
    identifier: str
    status: str | None
    start: Instant
    end: Instant
    site: str
    aperture: str
    # Preserve each profile and its DDOR children, in document order.
    profiles: tuple[tuple[str, tuple[str, ...]], ...]
    common: tuple[Reference, ...]

    def references(self) -> set[Reference]:
        refs = set(self.common)
        for profile, patterns in self.profiles:
            refs.add(("configurationProfileRef", profile))
            refs.update(("ddorScanPatternRef", pattern) for pattern in patterns)
        return refs


@dataclass(frozen=True)
class Allocation:
    record: Validated
    key: RequestKey
    origin: str
    generation: Instant
    version: int | None
    usage: str
    classification: str | None
    packages: tuple[Package, ...]

    def handle(self, package: Package) -> bytes:
        if package not in self.packages:
            raise GroundError(Code.HOLD, "package outside snapshot")
        return self.record.reference(
            "servicePackage",
            package.identifier,
            str(self.version) if self.version is not None else "unversioned",
        )


def _required(element, name: str) -> str:
    value = element.get(name)
    if not value or not value.strip():
        raise GroundError(Code.HOLD, f"missing {name}")
    return value


def _package(row, instant) -> Package:
    aperture = row.find(_NS + "apertureReference")
    if aperture is None:
        raise GroundError(Code.PROFILE, "only named apertures supported")
    start, end = instant(row, "beginningOfTrack"), instant(row, "endOfTrack")
    if start.ns >= end.ns:
        raise GroundError(Code.HOLD, "empty or inverted track")
    if start.error_ns is not None:
        Interval.track(start, end)
    online = row.find(_NS + "onlineSrvPkgType1")
    if online is None:
        raise GroundError(Code.PROFILE, "only Type 1 supported")
    common = tuple(
        (name, _required(online, name))
        for name in ("sicfRef", "trajectoryRef", "eventSequenceRef")
        if name in online.attrib
    )
    profiles = []
    for detail in online:
        # No concrete XML parameter substitutions in the selected CDE release.
        if detail.tag != _NS + "onlineSrvPkgType1Details" or any(
            child.tag != _NS + "ddorScanPatternDetails" for child in detail
        ):
            raise GroundError(Code.PROFILE, "unsupported Type 1 extension")
        patterns = tuple(_required(p, "ddorScanPatternRef") for p in detail)
        profiles.append((_required(detail, "configurationProfileRef"), patterns))
    return Package(
        _required(row, "servicePackageID"),
        row.get("servicePackageStatus"),
        start,
        end,
        _required(aperture, "siteRef"),
        _required(aperture, "apertureRef"),
        tuple(profiles),
        common,
    )


def import_spdf(
    validator: Validator,
    data: bytes,
    source: AuthenticatedSource,
    origins: Iterable[RequestKey],
    *,
    error_ns: int | None = None,
) -> Allocation:
    """Require exactly one authenticated origin, retaining duplicate candidates."""
    try:
        record = validator.validate(data, source)
    except GroundError as exc:
        # Type 2 requires a concrete configuration wrapper. None is in
        # this release, so XSD can fail before the validator's role check.
        if (
            exc.code == Code.XSD
            and _parse(data).find(
                f"{_NS}servicePkgBody/{_NS}servicePkg/{_NS}onlineSrvPkgType2"
            )
            is not None
        ):
            raise GroundError(Code.PROFILE, "unsupported inline Type 2") from exc
        raise
    if record.agreement.selection.family is not Family.SPDF:
        raise GroundError(Code.PROFILE, "expected SPDF input")
    header, body = _parse(record.original)
    mapping = record.agreement.mapping  # mandatory for CSSM, alias checked on input
    key = (
        source.scope,
        mapping.provider,
        mapping.spacecraft_id,
        _required(body, "serviceReqRef"),
    )
    matches = sum(key == origin for origin in origins)
    if matches != 1:
        raise GroundError(
            Code.HOLD, "missing origin" if not matches else "ambiguous origin"
        )

    def instant(row, name):
        return parse_code_b(_required(row, name), source.exchange_id, error_ns)

    packages = tuple(_package(row, instant) for row in body)
    if len({p.identifier for p in packages}) != len(packages):
        raise GroundError(Code.HOLD, "duplicate package identifier")
    # 902.4 §3.2.3.3 requires exact outer bounds when present.
    for name, bound, times in (
        ("startTime", min, (p.start.ns for p in packages)),
        ("endTime", max, (p.end.ns for p in packages)),
    ):
        if name in header.attrib and instant(header, name).ns != bound(
            times, default=None
        ):
            raise GroundError(Code.HOLD, "inconsistent service header interval")
    version = header.get("version")
    if version is not None and len(version) > 20:
        raise GroundError(Code.LIMIT, "version too long")
    return Allocation(
        record,
        key,
        _required(header, "originatingOrganization"),
        instant(header, "generationTime"),
        int(version) if version else None,
        header.get("servicePkgUsage"),
        header.get("securityClassification"),
        packages,
    )


def reconcile(current: Allocation, incoming: Allocation) -> Allocation:
    """ICD full snapshots. Return current on duplicate, hold conflicts or stale data."""
    if (
        current.key != incoming.key
        or current.record.agreement != incoming.record.agreement
    ):
        raise GroundError(Code.SOURCE, "different allocation stream")
    if (
        current.record.source.markings != incoming.record.source.markings
        or current.classification != incoming.classification
    ):
        raise GroundError(Code.HOLD, "changed security markings")
    if (
        current.record.original == incoming.record.original
        and current.generation.error_ns != incoming.generation.error_ns
    ):
        raise GroundError(Code.HOLD, "changed time uncertainty")
    if current.record.original == incoming.record.original:
        return current
    if current.record.source.exchange_id == incoming.record.source.exchange_id:
        raise GroundError(Code.HOLD, "conflicting transfer")
    old, new = current.generation, incoming.generation
    if (
        old.error_ns is None
        or new.error_ns is None
        or new.ns - new.error_ns <= old.ns + old.error_ns
    ):
        raise GroundError(Code.HOLD, "stale or unordered generation")
    if current.version is None or incoming.version != current.version + 1:
        raise GroundError(Code.HOLD, "missing, conflicting or nonconsecutive version")
    return incoming


# Local ICD definition format. Parameter keys include their resource path.
Parameters = tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Pin:
    reference: Reference
    digest: bytes
    overrides: Parameters = ()


@dataclass(frozen=True)
class Manifest:
    """Approved independently, bound to a specific observation and package."""

    handle: bytes
    relationship: Relationship
    pins: tuple[Pin, ...]


@dataclass(frozen=True)
class Effective:
    package: Package
    manifest: Manifest
    parameters: tuple[tuple[Reference, Parameters], ...]


def _fields(pairs) -> dict[str, str]:
    result = {}
    for key, value in pairs:
        if (
            not all(isinstance(s, str) and s.strip() for s in (key, value))
            or key in result
        ):
            raise GroundError(Code.HOLD, "invalid or duplicate parameter")
        result[key] = value
    return result


def resolve(
    allocation: Allocation,
    package: Package,
    manifest: Manifest,
    definitions: Mapping[Reference, bytes],
) -> Effective:
    """Resolve approved Type 1 data offline. No lookup by filename or fallback."""
    if not isinstance(manifest, Manifest) or manifest.handle != allocation.handle(
        package
    ):
        raise GroundError(Code.HOLD, "unapproved package or revision")
    if not isinstance(manifest.relationship, Relationship) or (
        manifest.relationship is Relationship.SINGLE and len(allocation.packages) != 1
    ):
        raise GroundError(Code.HOLD, "service relationship unresolved")
    required = package.references()
    if (
        len(manifest.pins) != len(required)
        or {pin.reference for pin in manifest.pins} != required
    ):
        raise GroundError(Code.HOLD, "definition set differs from agreement")
    parameters = []
    for pin in manifest.pins:
        raw = definitions.get(pin.reference)
        if not isinstance(raw, bytes) or sha256(raw).digest() != pin.digest:
            raise GroundError(Code.HOLD, "missing or changed definition")
        try:
            values = json.loads(raw.decode("utf-8"), object_pairs_hook=_fields)
        except (ValueError, RecursionError) as exc:
            raise GroundError(Code.HOLD, "invalid definition") from exc
        if not isinstance(values, dict) or not values:
            raise GroundError(Code.HOLD, "expected a nonempty parameter map")
        # JSON supplies a list of pairs. Only local overrides require tuples.
        if type(pin.overrides) is not tuple or any(
            type(pair) is not tuple or len(pair) != 2 for pair in pin.overrides
        ):
            raise GroundError(Code.HOLD, "expected a tuple of override pairs")
        changes = _fields(pin.overrides)
        if changes and (
            pin.reference[0]
            not in ("configurationProfileRef", "eventSequenceRef", "ddorScanPatternRef")
            or not changes.keys() <= values.keys()
        ):
            raise GroundError(Code.HOLD, "unsupported parameter override")
        parameters.append((pin.reference, tuple(sorted((values | changes).items()))))
    return Effective(package, manifest, tuple(sorted(parameters)))
