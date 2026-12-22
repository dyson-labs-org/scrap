"""Offline examples under explicit, synthetic test agreements."""

from collections import Counter
from dataclasses import replace
from pathlib import Path

from lxml import etree

from ground.scrap_ground import smurf, spdf, xml
from ground.scrap_ground.model import AuthenticatedSource, Family, Mapping
from ground.scrap_ground.time import NS, Interval
from ground.tests import test_mps as m
from ground.tests import test_smurf as s
from ground.tests import test_spdf as p

from . import check, report


def other_schema(directory):
    # Strict wildcard in the SMURF schema. Import the companion only for this
    # fixture, without changing the release, adapter or namespace allowlist.
    wrapper = b"""<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
      <xs:import namespace="urn:ccsds:schema:cssm" schemaLocation="902x09b01-SMURF.xsd"/>
      <xs:import namespace="urn:OtherTraj" schemaLocation="Example-902x09b01-SMURFSubmitTrajDataOther.xsd"/>
    </xs:schema>"""
    # The run always receives a private directory of verified files only.
    files = {
        xml.BASE + file.relative_to(directory).as_posix(): file.read_bytes()
        for file in (directory / xml.CSSM_DIR).rglob("*.xsd")
    }
    root = etree.fromstring(
        wrapper, xml._parser(files), base_url=xml.BASE + xml.CSSM_DIR + "test.xsd"
    )
    return etree.XMLSchema(root)


def agreement(name):
    if not name.startswith(xml.CSSM_DIR):
        return {"request.xml": m.SEND, "response.xml": m.READ, "plan.xml": m.RECEIVE}[
            Path(name).name
        ]
    icd = p.ICD if "SPDF_for_" in name else s.ICD
    if name.endswith("DDOR.xml"):
        return replace(
            icd,
            scope=replace(p.SCOPE, agreement="Service_Agreement_for_MEX"),
            mapping=Mapping("ESOC", "MEX", "vehicle-2"),
        )
    if name.endswith("PsDylTim.xml"):
        return replace(
            icd,
            scope=replace(p.SCOPE, agreement="Service_Agreement_for_TEST-SAT"),
            mapping=Mapping("ESOC", "UNR::TEST-SAT", "vehicle-3"),
        )
    return icd


def validate(directory, name, data, rejection=None):
    icd = agreement(name)
    with check(name, "XML"):
        root = xml._parse(data)
    with check(name, "schema"):
        entry, _ = xml._entry(icd.selection)
        if name.endswith("TrajDataOther.xml"):
            xsd = other_schema(directory)
        else:
            xsd = xml._schema(directory, entry)
        xsd.assertValid(root)
    if name.endswith("TrajDataOther.xml"):
        rejection = "unexpected-namespace: unexpected element namespace"
    elif "ComPlnReq-" in name or "SMURFSubmit" in name:
        rejection = "unsupported-profile: only new online requests supported"
    with check(name, "profile", rejection, unsupported=bool(rejection)):
        xml.Validator(directory, icd).validate(
            data, AuthenticatedSource(icd.scope, "offline")
        )
    return root


def run(directory, names):
    families = Counter(agreement(name).selection.family.value for name in names)
    report(
        "published and synthetic XML",
        "inventory",
        {
            Family.SMURF.value: 15,
            Family.SPDF.value: 2,
            Family.REQUEST.value: 1,
            Family.RESPONSE.value: 1,
            Family.PLAN.value: 1,
        },
        dict(families),
    )
    roots = {}
    for name in names:
        roots[Path(name).name] = validate(
            directory, name, (directory / name).read_bytes()
        )
    with check("published pairs", "correlation"):
        correlation(directory, roots)
    with check("derived SPDF snapshots", "semantic"):
        snapshots(directory)
    with check("scheduling controls", "semantic"):
        scheduling(directory, roots)
    with check("synthetic MPS files", "semantic"):
        planning(directory, roots)


def correlation(directory, roots):
    validator = xml.Validator(directory, p.ICD)
    key = p.origin(p.ICD, p.SMURF)

    def read(*origins):
        return spdf.import_spdf(validator, p.SPDF, p.SOURCE, origins)

    with check("XMM SnglPass", "correlation"):
        result = read(key)
        report(
            "XMM serviceReqRef", "correlation", list(p.KEY[1:]), list(result.key[1:])
        )
        report(
            "XMM scoped serviceReqID",
            "correlation",
            True,
            result.key == key == s.export(s.SINGLE).keys[0],
        )
    with check("XMM requestID as serviceReqID", "correlation", "hold: missing origin"):
        read((*key[:-1], s.SINGLE.request_id))
    with check("XMM duplicate origin", "correlation", "hold: ambiguous origin"):
        read(key, key)
    # No authenticated choice of the provider/agreement behind this shared
    # identifier. Neither pair of out-of-scope records can satisfy the ICD.
    for label, candidates in [
        ("providers", [(p.SCOPE, name, *key[2:]) for name in ("A", "B")]),
        (
            "agreements",
            [(replace(p.SCOPE, agreement=name), *key[1:]) for name in ("A", "B")],
        ),
    ]:
        with check(f"XMM unresolved {label}", "correlation", "hold: missing origin"):
            read(*candidates)
        with check(f"XMM scoped match among {label}", "correlation"):
            report(
                "XMM scoped match",
                "correlation",
                True,
                read(*candidates, key).key == key,
            )

    request, package = p.pair("DDOR")
    name = "Example-902x09b01-SrvPkgReq-DDOR.xml"
    icd = agreement(xml.CSSM_DIR + "Example-902x04b01-SPDF_for_" + name)
    validator = xml.Validator(directory, icd)
    source = replace(p.SOURCE, scope=icd.scope)
    key = p.origin(icd, request)
    ref = roots["Example-902x04b01-SPDF_for_" + name][1].get("serviceReqRef")
    report(
        "DDOR [serviceReqID, serviceReqRef]",
        "correlation",
        ["MEX-DDOR-Service-Request-0001", "MEX-Service-Request-0001"],
        [key[-1], ref],
    )
    with check("DDOR reference mismatch", "correlation", "hold: missing origin"):
        spdf.import_spdf(validator, package, source, [key])
    with check("DDOR corrected reference control", "correlation"):
        corrected = package.replace(
            f'serviceReqRef="{ref}"'.encode(), f'serviceReqRef="{key[-1]}"'.encode()
        )
        result = spdf.import_spdf(validator, corrected, source, [key])
        report("DDOR corrected reference", "correlation", True, result.key == key)


def snapshots(directory):
    validator = xml.Validator(directory, p.ICD)

    def read(data, error_ns=0):
        return spdf.import_spdf(validator, data, p.SOURCE, [p.KEY], error_ns=error_ns)

    report(
        "zero packages", "semantic", 0, len(read(p.SPDF.replace(p.ROW, b"")).packages)
    )
    two = p.ROW.replace(b"Package-0001", b"Package-0002")
    report(
        "multiple packages",
        "semantic",
        2,
        len(read(p.SPDF.replace(p.ROW, p.ROW + two)).packages),
    )
    with check("duplicate package", "semantic", "hold: duplicate package identifier"):
        read(p.SPDF.replace(p.ROW, p.ROW * 2))
    original = read(p.SPDF)
    report(
        "duplicate snapshot unchanged",
        "semantic",
        True,
        spdf.reconcile(original, read(p.SPDF)) is original,
    )
    with check(
        "operational package under test ICD",
        "profile",
        "environment-mismatch: package usage",
    ):
        read(p.SPDF.replace(b"INTERFACE-TEST", b"OPERATIONAL"))
    with check(
        "uncertainty consumes track", "semantic", "hold: invalid or empty interval"
    ):
        read(p.SPDF, 72000 * NS)

    track = original.packages[0]
    window = Interval.track(track.start, track.end)
    for label, when, expected in [
        ("inclusive start", track.start, "inside"),
        ("exclusive end", track.end, "outside"),
        ("uncertainty at end", replace(track.end, error_ns=1), "hold"),
        ("unknown uncertainty", replace(track.start, error_ns=None), "hold"),
    ]:
        report("XMM " + label, "semantic", expected, window.position(when))

    def resolve(snapshot, pins):
        row = snapshot.packages[0]
        manifest = spdf.Manifest(snapshot.handle(row), spdf.Relationship.SINGLE, pins)
        return spdf.resolve(snapshot, row, manifest, p.DEFINITIONS)

    with check("pinned XMM references", "semantic"):
        resolve(original, p.PINS)
    changed = read(p.SPDF.replace(p.PROFILE[1].encode(), b"another-profile"))
    with check(
        "changed configurationProfileRef",
        "semantic",
        "hold: definition set differs from agreement",
    ):
        resolve(changed, p.PINS)
    bad = replace(p.PINS[0], overrides=(["link.rate", "2"],))
    with check(
        "non-tuple local override",
        "semantic",
        "hold: expected a tuple of override pairs",
    ):
        resolve(original, (bad, *p.PINS[1:]))


def scheduling(directory, roots):
    prefix = "Example-902x09b01-SrvPkgReq-"
    rows = roots[prefix + "2SnglPasses.xml"][1:]
    projections = [
        replace(
            s.SINGLE,
            request_id=row.get("requestID"),
            service_req_id=row.get("serviceReqID"),
            bounds=smurf.BasicPass(
                row[-1].get("preferredStartTime"), int(row[-1].get("preferredDuration"))
            ),
        )
        for row in rows
    ]
    with check(
        prefix + "2SnglPasses.xml", "semantic", "hold: duplicate scoped serviceReqID"
    ):
        s.export(*projections)
    for suffix, constraint in [
        ("DDOR", "ddorScanPatternDetails"),
        ("BndyCnds-MultCons", "boundaryConds"),
        ("BndyCnds-PsDylTim", "boundaryConds"),
        ("SnglPass-MultCons", "site without apertureRef"),
    ]:
        name = prefix + suffix + ".xml"
        row = roots[name][1]
        if constraint.startswith("site"):
            present = any(
                "apertureRef" not in item.attrib
                for item in row.iter(s.N + "apertureReference")
            )
        else:
            present = row.find(".//" + s.N + constraint) is not None
        report(name, "constraint: " + constraint, True, present)
        # This is an output adapter. Signal the unsupported feature explicitly
        # on a typed request, never imply a SMURF wire import or round trip.
        with check(
            name,
            "semantic",
            "unsupported-profile: unsupported constraint",
            unsupported=True,
        ):
            s.export(replace(s.SINGLE, unsupported_constraints=(constraint,)))

    contacts = (s.contact(s.FIRST, 0, 60), s.contact(s.SECOND, 60, 120))
    with check("allowed handover", "semantic"):
        smurf.check_pass(s.MULTI, contacts)
    with check(
        "absent handover", "semantic", "hold: missing pass or too many handovers"
    ):
        smurf.check_pass(replace(s.MULTI, handover=None), contacts)

    delete = xml._parse(p.SMURF)
    old = delete[1]
    delete[1] = etree.Element(
        s.N + "deleteSrvPkgReq",
        requestID="op-delete",
        spaceUserNode="XMM",
        serviceReqRef=old.get("serviceReqID"),
        deletePending="true",
    )
    validate(
        directory,
        xml.CSSM_DIR + "synthetic-delete.xml",
        etree.tostring(delete),
        "unsupported-profile: only new online requests supported",
    )


def planning(directory, roots):
    reference = roots["request.xml"].findtext("requestFileBody/userReference")
    with check("request.xml + response.xml", "correlation"):
        response = m.import_response(
            directory, m.READ, m.SOURCE, m.RESPONSE, m.CATALOG, user_reference=reference
        )
        report(
            "response.xml",
            "semantic",
            ["ACCEPTED", "planning-request-93"],
            [response.status, response.instance.key],
        )
    with check("plan.xml", "semantic"):
        normal = m.plan()
        alternate = m.plan(m.PLAN.replace(b"<isAlternate>false", b"<isAlternate>true"))
        report(
            "released alternate",
            "semantic",
            [True, "RELEASED"],
            [alternate.alternate, alternate.status],
        )
    with check(
        "alternate with primary selection",
        "semantic",
        "hold: operator must select this exact released file",
    ):
        alternate.select(normal.handle())
    report(
        "explicit alternate selection",
        "semantic",
        True,
        alternate.select(alternate.handle()) == alternate.identity,
    )

    # Open content is valid under XSD but the profile excludes foreign names.
    request = xml._parse(m.send().original)
    value = request.find(".//argSpecValue")
    value.text = None
    etree.SubElement(value, "{urn:foreign}nested")
    with check("foreign nested argument", "schema"):
        xml._schema(directory, xml._entry(m.SEND.selection)[0]).assertValid(request)
    with check(
        "foreign nested argument",
        "profile",
        "unexpected-namespace: unexpected element namespace",
    ):
        xml.Validator(directory, m.SEND).validate(etree.tostring(request), m.SOURCE)
