"""Offline 902.9-B-1 Type 1 fixtures and physical constraints."""

import os
import unittest
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

from lxml import etree

from ground.scrap_ground.model import (
    Agreement,
    AuthenticatedSource,
    Code,
    Environment,
    Family,
    GroundError,
    Mapping,
    Role,
    Scope,
    Selection,
)
from ground.scrap_ground.smurf import (
    Aperture,
    BasicPass,
    Configuration,
    Contact,
    Handover,
    Header,
    NewOnline,
    check_pass,
    export_smurf,
)
from ground.scrap_ground.time import NS, parse_code_b
from ground.scrap_ground.xml import CSSM, CSSM_RELEASE, Validator

INPUTS = Path(os.environ["SCRAP_SCHEMA_DIR"])
SCOPE = Scope("peer", "Service_Agreement_for_XMM", "mission", Environment.TEST)
ICD = Agreement(
    SCOPE,
    Selection("scrap-ground/1", Role.OUTPUT, Family.SMURF, "902.9-B-1", CSSM_RELEASE),
    "retention",
    Mapping("ESOC", "XMM", "vehicle-1"),
)
SOURCE = AuthenticatedSource(SCOPE, "out-1", ("restricted",))
HEADER = Header("ESOC", "2021-056T21:13:00.000Z", 1, "test-only")
START = "2021-182T00:00:00Z"
T = parse_code_b(START, "fixture", 0).ns
FIRST = Aperture("New Norcia", "NNO2")
SECOND = Aperture("Cebreros", "CEB1", 2)
# Synthetic reconstruction of the pinned SnglPass service, plus markings.
SINGLE = NewOnline(
    "Request-123456",
    "XMM-Service-Request-0001",
    Configuration(
        "XMM_Config_Profile_for_New_Norcia",
        sicf="XMM_SICF_for_New_Norcia",
        trajectory="XMM_Tracjectory",
        event_sequence="XMM_Event_Sequence_for_New_Norcia",
    ),
    (FIRST,),
    BasicPass(START, 144000),
)
MULTI = replace(
    SINGLE,
    request_id="op-2",
    service_req_id="service-2",
    apertures=(SECOND, FIRST),
    bounds=BasicPass(START, 120, START, "2021-182T00:00:00.000000001Z", 100, 140),
    handover=Handover(1, -3, 5, 30),
)
N = f"{{{CSSM}}}"


def export(*requests, agreement=ICD, header=HEADER, source=SOURCE):
    return export_smurf(INPUTS, agreement, source, header, requests)


def contact(aperture, start, end):
    return Contact(aperture.site, aperture.aperture, T + start * NS, T + end * NS)


class SmurfTests(unittest.TestCase):
    def rejects(self, code, function, *args, **kwargs):
        with self.assertRaises(GroundError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)

    def test_single(self):
        result = export(SINGLE)
        record = result.record
        self.assertEqual(record.digest, sha256(record.original).digest())
        self.assertEqual(record.source, SOURCE)
        self.assertEqual(
            result.keys, ((SCOPE, "ESOC", "vehicle-1", SINGLE.service_req_id),)
        )
        self.assertEqual(
            Validator(INPUTS, ICD).validate(record.original, SOURCE), record
        )
        header, row = etree.fromstring(record.original)
        self.assertEqual(
            header.attrib,
            {
                "originatingOrganization": "ESOC",
                "generationTime": HEADER.generation_time,
                "version": "1",
                "securityClassification": "test-only",
                "utilizationReqStatus": "TEST",
            },
        )
        self.assertEqual(
            row.attrib,
            {
                "requestID": SINGLE.request_id,
                "serviceReqID": SINGLE.service_req_id,
                "spaceUserNode": "XMM",
                "serviceAgreementRef": SCOPE.agreement,
            },
        )
        self.assertEqual(
            row[0].attrib,
            {
                "trajectoryRef": SINGLE.configuration.trajectory,
                "eventSequenceRef": SINGLE.configuration.event_sequence,
                "sicfRef": SINGLE.configuration.sicf,
            },
        )
        self.assertEqual(
            row[0][0].get("configurationProfileRef"), SINGLE.configuration.profile
        )
        self.assertIsNone(row.find(N + "handover"))
        self.assertEqual(
            export(
                SINGLE,
                header=replace(HEADER, start_time="2099-001T00:00:00Z", end_time=START),
            ),
            result,
        )

    def test_batch(self):
        result = export(SINGLE, MULTI)
        self.assertEqual(
            [k[-1] for k in result.keys], [SINGLE.service_req_id, MULTI.service_req_id]
        )
        _, first, second = etree.fromstring(result.record.original)
        self.assertEqual(
            [r.get("requestID") for r in (first, second)],
            [SINGLE.request_id, MULTI.request_id],
        )
        self.assertEqual(
            [
                (x.get("priority"), x[0].get("apertureRef"))
                for x in second.findall(N + "apertureSelection")
            ],
            [("1", "NNO2"), ("2", "CEB1")],
        )
        self.assertEqual(
            second.find(N + "basicPass").attrib,
            {
                "preferredStartTime": START,
                "preferredDuration": "120",
                "earliestStartTime": START,
                "latestStartTime": MULTI.bounds.latest_start,
                "minimumDuration": "100",
                "maximumDuration": "140",
            },
        )
        self.assertEqual(
            second.find(N + "handover").attrib,
            {
                "maximumHandovers": "1",
                "minimumOverlap": "-3",
                "maximumOverlap": "5",
                "minimunSingleDuration": "30",
            },
        )

    def test_identifiers_and_omission(self):
        self.rejects(
            Code.HOLD, export, SINGLE, replace(MULTI, request_id=SINGLE.request_id)
        )
        self.rejects(
            Code.HOLD,
            export,
            SINGLE,
            replace(MULTI, service_req_id=SINGLE.service_req_id),
        )
        self.rejects(
            Code.PROFILE,
            export,
            SINGLE,
            agreement=replace(ICD, omit_smurf_agreement_ref=1),
        )
        omitted = replace(ICD, omit_smurf_agreement_ref=True)
        first = export(SINGLE, agreement=omitted)
        other = replace(omitted, scope=replace(SCOPE, agreement="another"))
        second = export(
            SINGLE, agreement=other, source=replace(SOURCE, scope=other.scope)
        )
        self.assertNotIn(b"serviceAgreementRef", first.record.original)
        self.assertEqual(first.record.original, second.record.original)
        self.assertNotEqual(first.keys, second.keys)
        self.assertEqual(first.keys, export(SINGLE).keys)
        self.rejects(Code.SOURCE, export, SINGLE, agreement=other)
        self.rejects(
            Code.SOURCE, Validator(INPUTS, ICD).validate, first.record.original, SOURCE
        )
        self.rejects(
            Code.SOURCE,
            Validator(INPUTS, other).validate,
            export(SINGLE).record.original,
            replace(SOURCE, scope=other.scope),
        )

    def test_operational(self):
        op = replace(ICD, scope=replace(SCOPE, environment=Environment.OPERATIONAL))
        self.rejects(Code.ENVIRONMENT, export, SINGLE, agreement=op)
        result = export(SINGLE, agreement=op, source=replace(SOURCE, scope=op.scope))
        self.assertIn(b'utilizationReqStatus="OPERATIONAL"', result.record.original)

    def test_atomic_unsupported(self):
        self.rejects(Code.HOLD, export)
        for operation in (
            "planning",
            "report",
            "entity",
            "type2",
            "replace",
            "delete",
            "submit",
            "unknown",
        ):
            with self.subTest(operation=operation):
                self.rejects(Code.PROFILE, export, SINGLE, operation, MULTI)
        for extra in ("passElevation", "boundaryConds", "retry", "delegation"):
            self.rejects(
                Code.PROFILE,
                export,
                SINGLE,
                replace(MULTI, unsupported_constraints=(extra,)),
            )

    def test_reject_unrepresentable(self):
        for invalid in [
            replace(SINGLE, request_id=" "),
            replace(SINGLE, service_req_id=""),
            replace(SINGLE, configuration=Configuration("", sicf="file")),
            replace(SINGLE, configuration=Configuration("x", trajectory=1)),
            replace(SINGLE, apertures=()),
            replace(SINGLE, apertures=(FIRST, FIRST)),
            replace(SINGLE, apertures=(replace(FIRST, priority=0),)),
            replace(SINGLE, apertures=(replace(FIRST, priority=True),)),
        ]:
            self.rejects(Code.HOLD, export, invalid)
        self.rejects(Code.XML, export, replace(SINGLE, request_id="invalid\x00"))
        self.rejects(
            Code.TIME,
            export,
            SINGLE,
            header=replace(HEADER, generation_time="2021-366T01:00:00Z"),
        )
        self.rejects(
            Code.TIME,
            export,
            replace(SINGLE, bounds=BasicPass("2021-182T00:00:00.0000000001Z", 10)),
        )

    def test_bounds(self):
        for changes in (
            {"earliest_start": MULTI.bounds.latest_start},
            {"latest_start": "2021-181T23:59:59Z"},
            {"minimum_duration": 121},
            {"maximum_duration": 119},
            {"minimum_duration": -1},
            {"preferred_duration": 0},
            {"preferred_duration": 0.5},
            {"maximum_duration": 2**32},
        ):
            self.rejects(
                Code.HOLD,
                export,
                replace(MULTI, bounds=replace(MULTI.bounds, **changes)),
            )
        for hand in (
            Handover(0, 0),
            Handover(1, 5, 4),
            Handover(1, -(2**31) - 1),
            Handover(1, 0, 2**31),
            Handover(1, 0, None, 0),
            Handover(1, 0, None, 141),
        ):
            self.rejects(Code.HOLD, export, replace(MULTI, handover=hand))

    def test_pass_boundaries(self):
        for duration in (100, 140):
            c = contact(FIRST, 0, duration)
            check_pass(MULTI, (c,))
            check_pass(
                MULTI, (replace(c, start_ns=c.start_ns + 1, end_ns=c.end_ns + 1),)
            )
            self.rejects(
                Code.HOLD,
                check_pass,
                MULTI,
                (replace(c, start_ns=c.start_ns + 2, end_ns=c.end_ns + 2),),
            )
        for duration in (99, 141):
            self.rejects(Code.HOLD, check_pass, MULTI, (contact(FIRST, 0, duration),))
        self.rejects(
            Code.HOLD, check_pass, MULTI, (contact(Aperture("Other", "NNO2"), 0, 120),)
        )

    def test_handover(self):
        first = contact(FIRST, 0, 60)
        for overlap in (-3, 0, 5):
            contacts = (first, contact(SECOND, 60 - overlap, 120))
            check_pass(MULTI, contacts)
            self.rejects(Code.HOLD, check_pass, replace(MULTI, handover=None), contacts)
        triple = (first, contact(SECOND, 60, 90), contact(FIRST, 90, 120))
        for contacts in (
            (first, contact(SECOND, 64, 120)),
            (first, contact(SECOND, 54, 120)),
            (contact(FIRST, 0, 29), contact(SECOND, 29, 120)),
            triple,
        ):
            self.rejects(Code.HOLD, check_pass, MULTI, contacts)
        check_pass(replace(MULTI, handover=Handover(2, 0, 0, 30)), triple)
