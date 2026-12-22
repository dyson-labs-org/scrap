"""CCSDS 902.9-B-1. One authenticated scope, atomic batches of Type 1 requests."""

from dataclasses import dataclass
from pathlib import Path

from lxml import etree

from .model import (
    Agreement,
    AuthenticatedSource,
    Code,
    Environment,
    Family,
    GroundError,
    Scope,
    Validated,
)
from .time import NS, parse_code_b
from .xml import CSSM, Validator

_NS = f"{{{CSSM}}}"


@dataclass(frozen=True)
class Header:
    origin: str
    generation_time: str
    version: int
    classification: str | None = None
    purpose: str | None = None
    description: str | None = None
    # Online requests ignore both header bounds (§3.6.2).
    start_time: str | None = None
    end_time: str | None = None


@dataclass(frozen=True)
class Configuration:
    profile: str
    sicf: str | None = None
    trajectory: str | None = None
    event_sequence: str | None = None


@dataclass(frozen=True)
class Aperture:
    site: str
    aperture: str
    priority: int = 1


@dataclass(frozen=True)
class BasicPass:
    preferred_start: str
    preferred_duration: int
    earliest_start: str | None = None
    latest_start: str | None = None
    minimum_duration: int | None = None
    maximum_duration: int | None = None


@dataclass(frozen=True)
class Handover:
    maximum_handovers: int
    minimum_overlap: int
    maximum_overlap: int | None = None
    minimum_single_duration: int | None = None


@dataclass(frozen=True)
class NewOnline:
    request_id: str
    service_req_id: str
    configuration: Configuration
    apertures: tuple[Aperture, ...]
    bounds: BasicPass
    handover: Handover | None = None
    # An upstream mapper must signal every other requested constraint.
    unsupported_constraints: tuple[str, ...] = ()


@dataclass(frozen=True)
class Export:
    record: Validated
    # Scope, provider, canonical spacecraft, serviceReqID. Same order as XML.
    keys: tuple[tuple[Scope, str, str, str], ...]


def _text(value: str) -> str:
    if type(value) is not str or not value.strip():
        raise GroundError(Code.HOLD, "missing text")
    return value


def _integer(value: int, low: int = 1, high: int = 0xFFFFFFFF) -> int:
    if type(value) is not int or not low <= value <= high:
        raise GroundError(Code.HOLD, "integer outside supported range")
    return value


def _supported(value, expected):
    # A subtype could carry additional critical constraints.
    if type(value) is not expected:
        raise GroundError(Code.PROFILE, f"expected supported {expected.__name__}")


def _time(value: str) -> int:
    # Nominal schedule values only. These are never dispatch clock readings.
    return parse_code_b(value, "SMURF", None).ns


def _check_bounds(bounds: BasicPass, start: int, duration_ns: int):
    if (bounds.earliest_start is not None and start < _time(bounds.earliest_start)) or (
        bounds.latest_start is not None and start > _time(bounds.latest_start)
    ):
        raise GroundError(Code.HOLD, "start outside bounds")
    if (
        bounds.minimum_duration is not None
        and duration_ns < _integer(bounds.minimum_duration, 0) * NS
    ) or (
        bounds.maximum_duration is not None
        and duration_ns > _integer(bounds.maximum_duration) * NS
    ):
        raise GroundError(Code.HOLD, "duration outside bounds")


def _check_request(request: NewOnline):
    _supported(request, NewOnline)
    _supported(request.unsupported_constraints, tuple)
    if request.unsupported_constraints:
        raise GroundError(Code.PROFILE, "unsupported constraint")
    _text(request.request_id)
    _text(request.service_req_id)
    _supported(request.configuration, Configuration)
    _text(request.configuration.profile)
    for ref in (
        request.configuration.sicf,
        request.configuration.trajectory,
        request.configuration.event_sequence,
    ):
        if ref is not None:
            _text(ref)
    _supported(request.apertures, tuple)
    if not request.apertures:
        raise GroundError(Code.HOLD, "missing aperture")
    seen = set()
    for item in request.apertures:
        _supported(item, Aperture)
        pair = _text(item.site), _text(item.aperture)
        _integer(item.priority)
        if pair in seen:
            raise GroundError(Code.HOLD, "duplicate aperture")
        seen.add(pair)
    bounds = request.bounds
    _supported(bounds, BasicPass)
    _check_bounds(
        bounds, _time(bounds.preferred_start), _integer(bounds.preferred_duration) * NS
    )
    hand = request.handover
    if hand is not None:
        _supported(hand, Handover)
        _integer(hand.maximum_handovers)
        _integer(hand.minimum_overlap, -(2**31), 2**31 - 1)
        if hand.maximum_overlap is not None:
            _integer(hand.maximum_overlap, hand.minimum_overlap, 2**31 - 1)
        if hand.minimum_single_duration is not None:
            _integer(
                hand.minimum_single_duration, 1, bounds.maximum_duration or 0xFFFFFFFF
            )


@dataclass(frozen=True)
class Contact:
    site: str
    aperture: str
    start_ns: int
    end_ns: int


def check_pass(request: NewOnline, contacts: tuple[Contact, ...]) -> None:
    """Screen ordered nominal contacts only. No authorization or dispatch decision."""
    _check_request(request)
    _supported(contacts, tuple)
    hand = request.handover
    if not contacts or len(contacts) - 1 > (hand.maximum_handovers if hand else 0):
        raise GroundError(Code.HOLD, "missing pass or too many handovers")
    allowed = {(item.site, item.aperture) for item in request.apertures}
    previous = None
    for item in contacts:
        _supported(item, Contact)
        if (_text(item.site), _text(item.aperture)) not in allowed:
            raise GroundError(Code.HOLD, "unrequested aperture")
        if (
            type(item.start_ns) is not int
            or type(item.end_ns) is not int
            or item.start_ns >= item.end_ns
        ):
            raise GroundError(Code.HOLD, "invalid track")
        if (
            hand
            and hand.minimum_single_duration
            and item.end_ns - item.start_ns < hand.minimum_single_duration * NS
        ):
            raise GroundError(Code.HOLD, "short single contact")
        if previous is not None:
            if previous.start_ns >= item.start_ns or previous.end_ns >= item.end_ns:
                raise GroundError(Code.HOLD, "unordered or nested contacts")
            overlap = previous.end_ns - item.start_ns
            if overlap < hand.minimum_overlap * NS or (
                hand.maximum_overlap is not None and overlap > hand.maximum_overlap * NS
            ):
                raise GroundError(Code.HOLD, "overlap outside handover constraints")
        previous = item
    first = contacts[0].start_ns
    _check_bounds(request.bounds, first, contacts[-1].end_ns - first)


def _add(parent, name, **attributes):
    row = etree.SubElement(parent, _NS + name)
    for key, value in attributes.items():
        if value is not None:
            row.set(key, str(value) if type(value) is int else _text(value))
    return row


def _write_request(root, agreement, request):
    row = _add(
        root,
        "newOnlineSrvPkgReq",
        requestID=request.request_id,
        serviceAgreementRef=None
        if agreement.omit_smurf_agreement_ref
        else agreement.scope.agreement,
        spaceUserNode=agreement.mapping.spacecraft_alias,
        serviceReqID=request.service_req_id,
    )
    config = request.configuration
    online = _add(
        row,
        "onlineSrvPkgType1",
        sicfRef=config.sicf,
        trajectoryRef=config.trajectory,
        eventSequenceRef=config.event_sequence,
    )
    _add(online, "onlineSrvPkgType1Details", configurationProfileRef=config.profile)
    for aperture in sorted(request.apertures, key=lambda a: a.priority):
        choice = _add(row, "apertureSelection", priority=aperture.priority)
        _add(
            choice,
            "apertureReference",
            siteRef=aperture.site,
            apertureRef=aperture.aperture,
        )
    bounds = request.bounds
    _add(
        row,
        "basicPass",
        preferredStartTime=bounds.preferred_start,
        preferredDuration=bounds.preferred_duration,
        earliestStartTime=bounds.earliest_start,
        latestStartTime=bounds.latest_start,
        minimumDuration=bounds.minimum_duration,
        maximumDuration=bounds.maximum_duration,
    )
    if (hand := request.handover) is not None:
        _add(
            row,
            "handover",
            maximumHandovers=hand.maximum_handovers,
            minimumOverlap=hand.minimum_overlap,
            maximumOverlap=hand.maximum_overlap,
            # Literal spelling in the pinned XSD, table 3-18 calls it minimumSingleDuration.
            minimunSingleDuration=hand.minimum_single_duration,
        )


def export_smurf(
    directory: Path,
    agreement: Agreement,
    source: AuthenticatedSource,
    header: Header,
    requests: tuple[NewOnline, ...],
) -> Export:
    """Emit all operations or raise. The requester reserves IDs before calling."""
    validator = Validator(directory, agreement)
    if agreement.selection.family is not Family.SMURF:
        raise GroundError(Code.PROFILE, "expected SMURF output")
    _supported(agreement.omit_smurf_agreement_ref, bool)
    _supported(header, Header)
    _supported(requests, tuple)
    if not requests:
        raise GroundError(Code.HOLD, "empty batch")
    _time(header.generation_time)
    _text(header.origin)
    for field in (header.classification, header.purpose, header.description):
        if field is not None:
            _text(field)
    _integer(header.version)
    mapping = agreement.mapping
    ids = set()
    keys = []
    for request in requests:
        _check_request(request)
        if request.request_id in ids:
            raise GroundError(Code.HOLD, "duplicate requestID")
        ids.add(request.request_id)
        keys.append(
            (
                agreement.scope,
                mapping.provider,
                mapping.spacecraft_id,
                request.service_req_id,
            )
        )
    if len(set(keys)) != len(keys):
        raise GroundError(Code.HOLD, "duplicate scoped serviceReqID")
    root = etree.Element(_NS + "srvMgtUtilReq", nsmap={None: CSSM})
    try:
        _add(
            root,
            "srvMgtUtilReqHeader",
            originatingOrganization=header.origin,
            generationTime=header.generation_time,
            version=header.version,
            utilizationReqStatus="TEST"
            if agreement.scope.environment is Environment.TEST
            else "OPERATIONAL",
            securityClassification=header.classification,
            purpose=header.purpose,
            description=header.description,
        )
        for request in requests:
            _write_request(root, agreement, request)
    except GroundError:
        raise
    except ValueError as exc:
        raise GroundError(Code.XML, "unrepresentable XML text") from exc
    data = etree.tostring(root, encoding="UTF-8", xml_declaration=True)
    return Export(validator.validate(data, source), tuple(keys))
