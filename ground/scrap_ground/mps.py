"""Independent 529.1 file roles. Records are planning evidence only."""

import json
from dataclasses import astuple, dataclass
from pathlib import Path

from lxml import etree

from .model import (
    Agreement,
    AuthenticatedSource,
    Code,
    Family,
    GroundError,
    Role,
    Scope,
    Validated,
)
from .time import Instant, Interval, mps, parse_mps
from .xml import MPS, Validator, _parse

XSI = "http://www.w3.org/2001/XMLSchema-instance"
TYPE = f"{{{XSI}}}type"


def _require(condition, reason: str) -> None:
    if not condition:
        raise GroundError(Code.HOLD, reason)


def _text(value: str) -> str:
    _require(type(value) is str and value.strip(), "expected nonempty string")
    return value


@dataclass(frozen=True)
class ObjectRef:
    domain: tuple[str, ...]
    kind: str
    key: str
    version: int
    area: str = "MPS"

    @property
    def logical_key(self):
        """Object scope and key independent of version (§7.3.2.4)."""
        return self.domain, self.area, self.kind, self.key

    def __post_init__(self):
        _require(type(self.domain) is tuple and self.domain, "missing domain")
        for field in (*self.domain, self.kind, self.key):
            _text(field)
        _require(_text(self.area) == "MPS", "unknown object area")
        _require(
            type(self.version) is int and 1 <= self.version <= 0xFFFFFFFF,
            "expected concrete object version",
        )


@dataclass(frozen=True)
class Catalog:
    """Trusted, immutable ICD snapshot. Never choose latest by sorting versions."""

    scope: Scope
    known: frozenset[ObjectRef]
    latest: tuple[ObjectRef, ...] = ()

    def __post_init__(self):
        _require(
            isinstance(self.known, frozenset)
            and isinstance(self.latest, tuple)
            and all(isinstance(ref, ObjectRef) for ref in self.known)
            and self.known.issuperset(self.latest),
            "invalid catalog snapshot",
        )

    def check(self, ref: ObjectRef, kind: str) -> ObjectRef:
        _require(
            type(ref) is ObjectRef and ref.kind == kind and ref in self.known,
            f"unresolved {kind}",
        )
        return ref


def _validator(directory, agreement, catalog, family, role):
    validator = Validator(directory, agreement)
    if agreement.selection.family != family or agreement.selection.role != role:
        raise GroundError(Code.PROFILE, "file role was not negotiated")
    if catalog.scope != agreement.scope:
        raise GroundError(Code.SOURCE, "wrong catalog scope")
    return validator


# F.1
@dataclass(frozen=True)
class Activity:
    definition: ObjectRef
    arguments: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Request:
    user_reference: str
    planning_period: str
    user: ObjectRef
    description: str
    activities: tuple[Activity, ...]
    validity: Interval | None = None
    # A standing order starts at validity.start, with zero tolerance.
    repeat_seconds: int | None = None
    critical_constraints: tuple[str, ...] = ()


def _field(parent, tag, value):
    try:
        etree.SubElement(parent, tag).text = _text(value)
    except (UnicodeError, ValueError) as exc:
        raise GroundError(Code.HOLD, f"invalid text for {tag}") from exc


def _write_ref(parent, tag, ref):
    node = etree.SubElement(parent, tag)
    domains = etree.SubElement(node, "domainList")
    for domain in ref.domain:
        _field(domains, "domain", domain)
    _field(node, "area", ref.area)
    _field(node, "type", ref.kind)
    _field(node, "key", ref.key)
    _field(node, "version", str(ref.version))


def export_request(
    directory: Path,
    agreement: Agreement,
    source: AuthenticatedSource,
    request: Request,
    catalog: Catalog,
) -> Validated:
    validator = _validator(directory, agreement, catalog, Family.REQUEST, Role.PRODUCER)
    # Structural subtypes can carry mandatory fields the wire mapping would drop.
    _require(type(request) is Request, "unsupported request shape")
    _require(
        type(request.critical_constraints) is tuple
        and not request.critical_constraints,
        "unmapped critical constraints",
    )
    _require(
        type(request.activities) is tuple and request.activities,
        "missing activities",
    )
    root = etree.Element(
        f"{{{MPS}}}{Family.REQUEST.value}", nsmap={"mps": MPS, "xsi": XSI}
    )
    header = etree.SubElement(root, "requestFileHeader")
    _field(header, "schemaVersion", "1.0")
    _field(header, "mission", agreement.scope.mission)
    _field(header, "topic", agreement.scope.environment.name)
    body = etree.SubElement(root, "requestFileBody")
    _field(body, "userReference", request.user_reference)
    _field(body, "planningPeriod", request.planning_period)
    validity = request.validity
    if validity is not None:
        _require(type(validity) is Interval, "invalid validity window")
        window = etree.SubElement(
            etree.SubElement(body, "validityTimeList"), "validityTime"
        )
        _field(window, "start", mps(validity.start, agreement.default_time_system))
        _field(window, "end", mps(validity.end, agreement.default_time_system))
    _field(body, "timeSystem", agreement.default_time_system)
    _write_ref(body, "user", catalog.check(request.user, "PlanningUser"))
    _field(body, "description", request.description)
    seconds = request.repeat_seconds
    _field(body, "standingOrder", "true" if seconds is not None else "false")
    activities = etree.SubElement(body, "activityList")
    if seconds is not None:
        _require(
            validity is not None and type(seconds) is int and 0 < seconds <= 2**31 - 1,
            "standing orders require bounded validity and positive cadence",
        )
        group = etree.SubElement(activities, "activity", {TYPE: "mps:ActivityNode"})
        repeat = etree.SubElement(group, "repetition", {TYPE: "mps:TemporalRepetition"})
        _field(repeat, "separationType", "ABSOLUTE")
        _field(
            repeat, "initialTime", mps(validity.start, agreement.default_time_system)
        )
        _field(repeat, "separation", f"PT{seconds}S")
        _field(repeat, "tolerance", "PT0S")
        activities = etree.SubElement(group, "activityList")
    for item in request.activities:
        _require(
            type(item) is Activity and type(item.arguments) is tuple,
            "invalid activity",
        )
        node = etree.SubElement(
            activities, "activity", {TYPE: "mps:SimpleActivityDetails"}
        )
        _write_ref(
            node,
            "activityDefinition",
            catalog.check(item.definition, "ActivityDefinition"),
        )
        if item.arguments:
            specs = etree.SubElement(node, "argSpecList")
            seen = set()
            for pair in item.arguments:
                _require(type(pair) is tuple and len(pair) == 2, "invalid argument")
                name, value = pair
                _require(_text(name) not in seen, "duplicate argument")
                seen.add(name)
                spec = etree.SubElement(specs, "argSpec")
                _field(spec, "argName", name)
                _field(
                    etree.SubElement(spec, "argSpecValueList"), "argSpecValue", value
                )
    return validator.validate(
        etree.tostring(root, encoding="UTF-8", xml_declaration=True), source
    )


def _integer(value):
    try:
        return int(value)
    except ValueError as exc:
        raise GroundError(Code.HOLD, "unsupported integer representation") from exc


def _domain(node):
    return tuple(_text(x.text) for x in node.findall("domainList/domain"))


class _Reader:
    """Read only the exact bytes accepted by the pinned, offline validator."""

    def __init__(self, directory, agreement, source, data, catalog, family):
        validator = _validator(directory, agreement, catalog, family, Role.CONSUMER)
        self.record = validator.validate(data, source)
        root = _parse(self.record.original)
        self.catalog = catalog
        self.body = root[-1]
        self.resolutions = []
        self.default = ()
        if len(root) == 2:
            header = root[0]
            _require(
                header.findtext("schemaVersion") in (None, "1.0"), "schema version"
            )
            self.default = _domain(header)
            if header.find("creationTime") is not None:
                self.time(header, "creationTime")

    def time(self, node, name) -> Instant:
        return parse_mps(
            node.findtext(name),
            self.record.source.exchange_id,
            None,
            self.record.agreement.default_time_system,
        )

    def ref(self, node, kind: str, *, identity=False) -> ObjectRef:
        domain = self.default if node.find("domainList") is None else _domain(node)
        area = node.findtext("area", "MPS")
        _require(node.findtext("type", kind) == kind, f"expected {kind}")
        key = node.findtext("key")
        version = _integer(node.findtext("version"))
        if version == 0 and not identity:
            pins = [
                ref
                for ref in self.catalog.latest
                if ref.logical_key == (domain, area, kind, key)
            ]
            _require(len(pins) == 1, "unresolved or ambiguous latest")
            self.resolutions.append(pins[0])
            return pins[0]
        return ObjectRef(domain, kind, key, version, area)


# F.2
@dataclass(frozen=True)
class Response:
    record: Validated
    user_reference: str
    instance: ObjectRef
    status: str | None
    output_plans: tuple[ObjectRef, ...]
    status_info: str | None
    error_code: int | None
    error_info: str | None


def import_response(
    directory: Path,
    agreement: Agreement,
    source: AuthenticatedSource,
    data: bytes,
    catalog: Catalog,
    *,
    user_reference: str,
) -> Response:
    reader = _Reader(directory, agreement, source, data, catalog, Family.RESPONSE)
    body = reader.body
    _require(
        body.findtext("userReference") == _text(user_reference),
        "unknown caller reference",
    )
    _require(body.find("returnDataList") is None, "return data needs interpretation")
    instance = reader.ref(body.find("instance"), "RequestInstance")
    plans = tuple(
        reader.ref(ref, "Plan")
        for ref in body.findall("outputPlanRefList/outputPlanRef")
    )
    status = body.findtext("status")
    _require(
        not plans
        or status in (None, "PLANNED", "PROCESSING", "PROCESSED", "TERMINATED"),
        "unexpected output plans",
    )
    code = body.findtext("errorCode")
    return Response(
        reader.record,
        user_reference,
        instance,
        status,
        plans,
        body.findtext("statusInfo"),
        _integer(code) if code is not None else None,
        body.findtext("errorInfo"),
    )


# F.3
@dataclass(frozen=True)
class Trigger:
    predicted: Instant
    planned: Instant


@dataclass(frozen=True)
class PlannedActivity:
    identity: ObjectRef
    definition: ObjectRef
    source: ObjectRef
    arguments: tuple[tuple[str, str], ...]
    start: Trigger
    end: Trigger
    required_start: Instant | None


@dataclass(frozen=True)
class Revision:
    revised_plan: ObjectRef
    start: Instant
    end: Instant
    changes: tuple[tuple[ObjectRef, str], ...]


@dataclass(frozen=True)
class Plan:
    record: Validated
    identity: ObjectRef
    status: str
    alternate: bool
    precursor: ObjectRef | None
    revisions: tuple[Revision, ...]
    validity: tuple[Instant, Instant]
    period: tuple[Trigger, Trigger]
    activities: tuple[PlannedActivity, ...]

    resolutions: tuple[ObjectRef, ...]

    def handle(self) -> bytes:
        # Identical XML can acquire a different meaning under a later catalog.
        key = json.dumps(
            [self.identity.key, [astuple(ref) for ref in self.resolutions]],
            separators=(",", ":"),
        )
        return self.record.reference("plan-selection", key, str(self.identity.version))

    def select(self, approved_handle: bytes) -> ObjectRef:
        """Match a separate operator choice. Never release or authorize a task."""
        _require(
            self.status == "RELEASED" and approved_handle == self.handle(),
            "operator must select this exact released file",
        )
        return self.identity


def _true(text):
    return text.strip() in ("true", "1")


def _typed(node, kind):
    _require(node is not None, f"missing {kind}")
    prefix, _, local = node.get(TYPE, "").strip().rpartition(":")
    _require(
        local == kind and node.nsmap.get(prefix or None) == MPS, f"need MPS {kind}"
    )


def _trigger(reader, node):
    _typed(node, "TimeTrigger")
    return Trigger(reader.time(node, "time"), reader.time(node, "triggerTime"))


def _window(reader, node, start, end):
    first, last = reader.time(node, start), reader.time(node, end)
    _require(first.ns < last.ns, "empty or reversed time window")
    return first, last


def _triggers(reader, node, start, end):
    first, last = _trigger(reader, node.find(start)), _trigger(reader, node.find(end))
    _require(
        first.planned.ns < last.planned.ns and first.predicted.ns < last.predicted.ns,
        "empty or reversed triggers",
    )
    return first, last


def _arguments(node):
    arguments = {}
    for arg in node.findall("argumentList/argument"):
        name = _text(arg.findtext("argName"))
        values = arg.findall("argValueList/argValue")
        _require(
            name not in arguments and len(values) == 1,
            "duplicate or non-scalar argument",
        )
        value = values[0]
        _require(len(value) == 0 and not value.attrib, "unsupported argument content")
        arguments[name] = _text(value.text)
    return tuple(arguments.items())


def _activity(reader, node):
    for field in (
        "relatedEvent",
        "childList",
        "effectList",
        "duration",
        "subPlan",
        "tagList",
        "returnDataList",
    ):
        _require(node.find(field) is None, f"unsupported activity field {field}")
    identity = reader.ref(node.find("identity"), "ActivityInstance", identity=True)
    definition = reader.catalog.check(
        reader.ref(node.find("definition"), "ActivityDefinition"), "ActivityDefinition"
    )
    # Source is polymorphic. Do not infer the type from a matching key.
    source = node.find("source")
    _require(
        source.findtext("area") == "MPS"
        and source.findtext("type") == "RequestInstance",
        "need explicit MPS RequestInstance source",
    )
    request = reader.catalog.check(
        reader.ref(source, "RequestInstance"), "RequestInstance"
    )
    start, end = _triggers(reader, node, "start", "end")
    constraint = node.find("constraints")
    required = None
    if constraint is not None:
        _typed(constraint, "TimeConstraint")
        _require(
            not _true(constraint.findtext("negate", "false"))
            and constraint.findtext("timeRef/position") in ("0", "0.0")
            and constraint.find("time") is not None,
            "only positive absolute start constraints supported",
        )
        required = reader.time(constraint, "time")
        _require(required.ns == start.planned.ns, "planned start violates constraint")
    return PlannedActivity(
        identity, definition, request, _arguments(node), start, end, required
    )


def _revision(reader, node, identity):
    prior = reader.catalog.check(reader.ref(node.find("revisedPlan"), "Plan"), "Plan")
    _require(prior != identity, "self revision")
    changes = []
    for change in node.findall("itemRevisionList/itemRevision"):
        item = change.find("itemRef")
        _require(
            item.findtext("area") == "MPS"
            and item.findtext("type") == "ActivityInstance",
            "need explicit activity revision type",
        )
        changes.append(
            (reader.ref(item, "ActivityInstance"), change.findtext("revisionStatus"))
        )
    return Revision(
        prior, *_window(reader, node, "revisionStart", "revisionEnd"), tuple(changes)
    )


def import_plan(
    directory: Path,
    agreement: Agreement,
    source: AuthenticatedSource,
    data: bytes,
    catalog: Catalog,
) -> Plan:
    reader = _Reader(directory, agreement, source, data, catalog, Family.PLAN)
    body = reader.body
    _require(
        not _true(body.findtext("isPatchPlan")) and body.find("targetPlan") is None,
        "unsupported patch plan",
    )
    _require(
        body.find("resourceList") is None
        and body.find("items/plannedEventList") is None,
        "unsupported resources or events",
    )
    identity = reader.ref(body.find("identity"), "Plan", identity=True)
    precursor = None
    if body.find("precursorPlan") is not None:
        precursor = catalog.check(
            reader.ref(body.find("precursorPlan"), "Plan"), "Plan"
        )
        _require(precursor != identity, "self precursor")
        if precursor.logical_key == identity.logical_key:
            _require(
                precursor.version + 1 == identity.version,
                "plan version gap or reversal",
            )
    revisions = tuple(
        _revision(reader, node, identity)
        for node in body.findall("revisionList/revision")
    )
    info = body.find("information")
    reader.time(info, "productionTime")
    validity = _window(reader, info, "validityStart", "validityEnd")
    period = _triggers(reader, info, "planPeriodStart", "planPeriodEnd")
    activities = tuple(
        _activity(reader, item)
        for item in body.findall("items/plannedActivityList/plannedActivity")
    )
    current = {a.identity.logical_key: a.identity for a in activities}
    _require(len(current) == len(activities), "duplicate activity")
    for activity in activities:
        _require(
            activity.start.planned.ns < period[1].planned.ns
            and activity.end.planned.ns > period[0].planned.ns,
            "activity outside plan period",
        )
    changed = set()
    for revision in revisions:
        for item, status in revision.changes:
            change = (revision.revised_plan, item.logical_key)
            _require(change not in changed, "duplicate activity revision")
            changed.add(change)
            present = current.get(item.logical_key)
            _require(
                (status == "DELETED" and present is None)
                or (status in ("NEW", "MODIFIED") and present == item),
                "inconsistent activity revision",
            )
    return Plan(
        reader.record,
        identity,
        body.findtext("status"),
        _true(body.findtext("isAlternate")),
        precursor,
        revisions,
        validity,
        period,
        activities,
        tuple(reader.resolutions),
    )
