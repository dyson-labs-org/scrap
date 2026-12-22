"""Trusted scheduling inputs to the single-owner reconciliation model."""

import json
from dataclasses import asdict, astuple, dataclass
from hashlib import sha256

from .. import mps, smurf, spdf
from ..model import Code, GroundError
from ..time import Instant, Interval, Position


def require(condition, detail):
    if not condition:
        raise GroundError(Code.HOLD, detail)


def key(*parts):
    return json.dumps(parts, sort_keys=True, separators=(",", ":"), allow_nan=False)


def handle(*parts):
    return sha256(key(*parts).encode("ascii")).hexdigest()


def identifiers(*values):
    require(all(type(v) is str and v.strip() for v in values), "missing identifier")


@dataclass(frozen=True)
class Booking:
    """One scoped originating request and the exact approved constraints."""

    origin: spdf.RequestKey
    request: smurf.NewOnline
    reference: str

    def __post_init__(self):
        identifiers(self.reference)
        require(self.origin[-1] == self.request.service_req_id, "serviceReqID")
        smurf._check_request(self.request)


@dataclass(frozen=True)
class Package:
    """Normalized provider confirmation for a whole pass (not an SPDF status)."""

    identifier: str
    request_ref: str
    allocation_ref: str
    configuration: str
    contacts: tuple[smurf.Contact, ...]

    def check(self, booking):
        identifiers(self.identifier, self.allocation_ref, self.configuration)
        require(self.request_ref == booking.reference, "wrong originating request")
        smurf.check_pass(booking.request, self.contacts)

    @property
    def reference(self):
        return handle("confirmed-package", asdict(self))


def from_spdf(booking, allocation, manifest, definitions):
    """Single, exact-time Type 1 path. Caller separately authenticates confirmation."""
    require(allocation.key == booking.origin, "allocation scope")
    require(
        len(allocation.packages) == 1
        and manifest.relationship is spdf.Relationship.SINGLE,
        "need single allocation",
    )
    (row,) = allocation.packages
    require(
        row.status == "SCHEDULED" and allocation.version is not None,
        "need versioned scheduled row",
    )
    require(row.start.error_ns == row.end.error_ns == 0, "uncertain nominal bounds")
    config = booking.request.configuration
    expected = {("configurationProfileRef", config.profile)}
    for name, ref in (
        ("sicfRef", config.sicf),
        ("trajectoryRef", config.trajectory),
        ("eventSequenceRef", config.event_sequence),
    ):
        if ref is not None:
            expected.add((name, ref))
    require(
        row.references() == expected and row.profiles == ((config.profile, ()),),
        "changed configuration references",
    )
    effective = spdf.resolve(allocation, row, manifest, definitions)
    result = Package(
        row.identifier,
        booking.reference,
        allocation.handle(row).hex(),
        handle(
            "effective",
            effective.parameters,
            [(p.reference, p.digest.hex(), p.overrides) for p in manifest.pins],
        ),
        (smurf.Contact(row.site, row.aperture, row.start.ns, row.end.ns),),
    )
    result.check(booking)
    return result


def restore_booking(data):
    # Persist only JSON, never deserialize executable objects.
    from ..model import Environment, Scope

    scope, *rest = data["origin"]
    scope = Scope(**(scope | {"environment": Environment(scope["environment"])}))
    r = data["request"]
    return Booking(
        (scope, *rest),
        smurf.NewOnline(
            r["request_id"],
            r["service_req_id"],
            smurf.Configuration(**r["configuration"]),
            tuple(smurf.Aperture(**a) for a in r["apertures"]),
            smurf.BasicPass(**r["bounds"]),
            smurf.Handover(**r["handover"]) if r["handover"] is not None else None,
            tuple(r["unsupported_constraints"]),
        ),
        data["reference"],
    )


def propose(state, operation, action, target, replacement, delete_pending):
    identifiers(operation)
    require(
        not state["pending"] and operation not in state["operations"],
        "busy or reused operation",
    )
    require(
        action
        in (
            "book",
            "replace-request",
            "delete-request",
            "replace-package",
            "delete-package",
        ),
        "unknown operation",
    )
    if action == "book":
        require(
            state["request"] in (None, "closed") and target is None, "already booked"
        )
    else:
        require(state["request"] == "active", "inactive request")
        if action.endswith("-package"):
            require(
                state["packages"].get(target, {}).get("status") == "pending"
                and state["packages"][target]["request_ref"]
                == state["booking"]["reference"],
                "package not pending",
            )
        else:
            require(target == state["booking"]["reference"], "wrong request")
    if action in ("book", "replace-request"):
        require(type(replacement) is Booking, "need complete request")
        require(key(*astuple(replacement.origin[0])) == state["scope"], "wrong scope")
        require(
            replacement.request.request_id == operation
            and replacement.reference not in state["requests"]
            and key(asdict(replacement)["origin"]) not in state["origins"],
            "request reuse",
        )
        if action == "replace-request":
            require(
                replacement.origin[:-1]
                == restore_booking(state["booking"]).origin[:-1],
                "changed provider",
            )
    elif action == "replace-package":
        require(type(replacement) is Package, "need full replacement")
        replacement.check(restore_booking(state["booking"]))
    else:
        require(replacement is None, "unexpected replacement")
    if action == "delete-request":
        require(type(delete_pending) is bool, "need explicit deletePending")
    else:
        require(delete_pending is None, "unexpected deletePending")
    state["operations"].append(operation)
    if type(replacement) is Booking:
        state["requests"].append(replacement.reference)
        state["origins"].append(key(asdict(replacement)["origin"]))
    state["pending"] = {
        "operation": operation,
        "action": action,
        "target": target,
        "replacement": asdict(replacement) if replacement else None,
        "delete_pending": delete_pending,
    }


def provider(state, operation, decision, packages, target):
    rows = state["packages"]
    if decision in ("executing", "completed", "aborted"):
        require(
            not packages
            and target in rows
            and operation == rows[target]["request_ref"],
            "unknown package",
        )
        legal = {
            "pending": ("executing", "completed", "aborted"),
            "executing": ("completed", "aborted"),
        }
        require(
            decision in legal.get(rows[target]["status"], ()), "illegal package status"
        )
        rows[target]["status"] = decision
        return
    change = state["pending"]
    require(
        change and operation == change["operation"] and target is None,
        "uncorrelated response",
    )
    if decision == "failed":
        require(not packages, "ambiguous failure")
        state["pending"] = None
        return
    require(decision == "confirmed", "unknown decision")
    action, old = change["action"], change["target"]
    if action.endswith("-package"):
        require(rows[old]["status"] == "pending", "already executing or completed")
        rows[old]["status"] = "superseded" if action == "replace-package" else "deleted"
    if action == "replace-package":
        require(
            len(packages) == 1
            and key(asdict(packages[0])) == key(change["replacement"]),
            "different replacement",
        )
    if action.startswith("delete"):
        require(not packages, "unexpected allocation")
    if action in ("delete-request", "replace-request"):
        if action == "replace-request" or change["delete_pending"]:
            for row in rows.values():
                if row["request_ref"] == old and row["status"] == "pending":
                    row["status"] = (
                        "deleted" if action == "delete-request" else "superseded"
                    )
        state["request"] = "closed"
    if action in ("book", "replace-request"):
        state["booking"] = change["replacement"]
        state["request"] = "active"
    for package in packages:
        package.check(restore_booking(state["booking"]))
        require(
            package.identifier not in rows
            and package.allocation_ref not in state["allocations"],
            "need fresh allocation",
        )
        rows[package.identifier] = dict(
            status="pending", reference=package.reference, **asdict(package)
        )
        state["allocations"].append(package.allocation_ref)
    state["pending"] = None


def select(state, plan: mps.Plan, approved: bytes, error_ns: int):
    """Full released plans with explicit lineage and a trusted UTC error bound."""
    identity = plan.select(approved)
    require(key(*astuple(plan.record.source.scope)) == state["scope"], "wrong scope")
    require(type(error_ns) is int and error_ns >= 0, "need MPS clock bound")
    start, end = (t.planned.ns for t in plan.period)
    lo, hi = (t.ns for t in plan.validity)
    validity = Interval(max(start, lo) + error_ns, min(end, hi) - error_ns)
    activities = {}
    for a in plan.activities:
        # Preserve semantic content, ignoring exchange IDs and original time spellings.
        logical = key(a.identity.logical_key)
        activities[logical] = {
            "version": a.identity.version,
            "fingerprint": handle(
                asdict(a.definition),
                asdict(a.source),
                a.arguments,
                a.start.planned.ns,
                a.end.planned.ns,
                a.start.predicted.ns,
                a.end.predicted.ns,
                a.required_start is not None,
            ),
            "start": a.start.planned.ns,
            "end": a.end.planned.ns,
            "fixed": a.required_start is not None,
            "ref": plan.record.reference(
                "activity", logical, str(a.identity.version)
            ).hex(),
        }
    plans = state["plans"]
    previous = plans[-1] if plans else None
    require(
        identity.version == (previous["version"] + 1 if previous else 1),
        "plan gap or stale plan",
    )
    if previous is None:
        require(plan.precursor is None and not plan.revisions, "missing baseline")
    else:
        require(
            plan.precursor
            and key(asdict(plan.precursor)) == previous["identity"]
            and plan.precursor.logical_key == identity.logical_key,
            "wrong precursor",
        )
        require(
            start - error_ns > previous["effective"] + previous["error"],
            "unordered effective time",
        )
        old = previous["activities"]
        changes = {}
        last = None
        for revision in plan.revisions:
            require(
                revision.revised_plan == plan.precursor
                and (last is None or revision.start.ns >= last),
                "ambiguous revision lineage",
            )
            last = revision.end.ns
            # Local ICD: a revision spans its affected planned intervals.
            # Deleted items can only be timed from the retained predecessor.
            starts, ends = [], []
            for ref, status in revision.changes:
                name = key(ref.logical_key)
                item = (old if status == "DELETED" else activities).get(name)
                require(
                    item and item["start"] < end and item["end"] > start,
                    "revision outside plan or missing activity",
                )
                starts.append(item["start"])
                ends.append(item["end"])
                changes[name] = (ref.version, status)
            require(
                starts
                and starts == sorted(starts)
                and starts[0] == revision.start.ns
                and max(ends) == revision.end.ns,
                "inconsistent revision timing or item order",
            )
        expected = {}
        for name in old.keys() | activities.keys():
            if name not in activities:
                expected[name] = (old[name]["version"], "DELETED")
            elif name not in old:
                require(
                    not any(name in p["activities"] for p in plans),
                    "deleted activity reuse",
                )
                expected[name] = (activities[name]["version"], "NEW")
            elif activities[name]["version"] != old[name]["version"]:
                require(
                    activities[name]["version"] == old[name]["version"] + 1,
                    "activity version",
                )
                expected[name] = (activities[name]["version"], "MODIFIED")
            else:
                require(
                    activities[name]["fingerprint"] == old[name]["fingerprint"],
                    "silent activity edit",
                )
        require(expected == changes, "revision differs from full snapshot")
    plans.append(
        {
            "identity": key(asdict(identity)),
            "version": identity.version,
            "effective": start,
            "error": error_ns,
            "window": asdict(validity),
            "alternate": plan.alternate,
            "activities": activities,
            "reference": approved.hex(),
            "exchange": plan.record.source.exchange_id,
            "digest": plan.record.digest.hex(),
        }
    )


def references(state, task, now: Instant):
    require(now.error_ns is not None, "unknown clock")
    refs = []
    if task["package"] is not None:
        row = state["packages"].get(task["package"])
        require(row and row["status"] == "pending", "need confirmed pending allocation")
        require(
            any(
                Interval(c["start_ns"], c["end_ns"]).position(now) == Position.INSIDE
                for c in row["contacts"]
            ),
            "outside confirmed contacts",
        )
        refs.extend((row["request_ref"], row["reference"]))
    if task["activity"] is not None:
        plan = next(
            (
                p
                for p in reversed(state["plans"])
                if p["effective"] - p["error"] <= now.ns + now.error_ns
            ),
            None,
        )
        require(
            plan and Interval(**plan["window"]).position(now) == Position.INSIDE,
            "no unambiguous effective plan",
        )
        a = plan["activities"].get(task["activity"])
        require(
            a
            and Interval(a["start"] + plan["error"], a["end"] - plan["error"]).position(
                now
            )
            == Position.INSIDE,
            "missing activity or outside planned window",
        )
        if a["fixed"]:
            require(
                now.error_ns == plan["error"] == 0 and now.ns == a["start"],
                "fixed start",
            )
        refs.extend((plan["reference"], a["ref"]))
    return refs
