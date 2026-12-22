import os
import unittest
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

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
from ground.scrap_ground.spdf import (
    Manifest,
    Pin,
    Relationship,
    import_spdf,
    reconcile,
    resolve,
)
from ground.scrap_ground.time import NS, Interval
from ground.scrap_ground.xml import CSSM, CSSM_DIR, CSSM_RELEASE, Validator, _parse

INPUTS = Path(os.environ["SCRAP_SCHEMA_DIR"])
SCOPE = Scope("peer", "Service_Agreement_for_XMM", "mission", Environment.TEST)
SOURCE = AuthenticatedSource(SCOPE, "exchange-1", ("internal",))
ICD = Agreement(
    SCOPE,
    Selection("scrap-ground/1", Role.INPUT, Family.SPDF, "902.4-B-1", CSSM_RELEASE),
    "retention-1",
    Mapping("ESOC", "XMM", "vehicle-1"),
)
KEY = (SCOPE, "ESOC", "vehicle-1", "XMM-Service-Request-0001")


def pair(name):
    request = f"Example-902x09b01-SrvPkgReq-{name}.xml"
    return tuple(
        (INPUTS / CSSM_DIR / file).read_bytes()
        for file in (request, "Example-902x04b01-SPDF_for_" + request)
    )


SMURF, SPDF = pair("SnglPass")
START = b"2021-182T00:00:00Z"
END = b"2021-183T16:00:00Z"
ROW = SPDF[
    SPDF.index(b"<servicePkg ") : SPDF.index(b"</servicePkg>") + len(b"</servicePkg>")
]
PROFILE = ("configurationProfileRef", "XMM_Config_Profile_for_New_Norcia")
EVENTS = ("eventSequenceRef", "XMM_Event_Sequence_for_New_Norcia")
TRAJECTORY = ("trajectoryRef", "XMM_Tracjectory")  # spelling in the published pair
DEFINITIONS = {
    PROFILE: b'{"link.rate":"1","antenna.band":"S"}',
    EVENTS: b'{"link.offset":"10"}',
    TRAJECTORY: b'{"orbit.ephemeris":"xyz"}',
    ("sicfRef", "XMM_SICF_for_New_Norcia"): b'{"link.interface":"A"}',
}
PINS = tuple(Pin(key, sha256(raw).digest()) for key, raw in DEFINITIONS.items())


def origin(icd, request):
    selection = replace(
        icd.selection, role=Role.OUTPUT, family=Family.SMURF, edition="902.9-B-1"
    )
    record = Validator(INPUTS, replace(icd, selection=selection)).validate(
        request, AuthenticatedSource(icd.scope, "origin")
    )
    row = _parse(record.original).find(f"{{{CSSM}}}newOnlineSrvPkgReq")
    return (
        icd.scope,
        icd.mapping.provider,
        icd.mapping.spacecraft_id,
        row.get("serviceReqID"),
    )


class SPDFTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.validator = Validator(INPUTS, ICD)

    def rejects(self, code, fn, *args):
        with self.assertRaises(GroundError) as exc:
            fn(*args)
        self.assertEqual(exc.exception.code, code)
        return exc.exception

    def read(self, data=SPDF, source=SOURCE, origins=(KEY,), uncertainty=0):
        return import_spdf(self.validator, data, source, origins, error_ns=uncertainty)

    def test_published_single_pass(self):
        self.assertEqual(
            sha256(SMURF).hexdigest(),
            "ae65d39e350419b9d358eeb1c8a7ad246f43ac9c725b01dd7b5773c05f441a5b",
        )
        self.assertEqual(
            sha256(SPDF).hexdigest(),
            "bf7333424cd35c7d10ed2d842b76620b4e00cfcf3bff78e15c272f30f17fb235",
        )
        result = self.read(origins=[origin(ICD, SMURF)])
        self.assertEqual(result.key, KEY)
        self.assertEqual(result.record.original, SPDF)
        self.assertEqual(result.record.digest, sha256(SPDF).digest())
        self.assertEqual(result.record.source, SOURCE)
        self.assertEqual(result.usage, "INTERFACE-TEST")
        self.assertEqual(result.origin, "ESOC")
        self.assertEqual(result.generation.original, "2021-056T21:38:00.000Z")
        self.assertEqual(result.version, 1)
        (row,) = result.packages
        self.assertIsNone(row.status)
        self.assertEqual(
            row.identifier, "XMM-Service-Request-0001-Service-Package-0001"
        )
        self.assertEqual((row.site, row.aperture), ("New Norcia", "NNO2"))
        self.assertEqual(row.end.ns - row.start.ns, 144000 * NS)
        self.assertEqual(row.references(), set(DEFINITIONS))

    def test_published_ddor_rejected_only_at_correlation(self):
        request, package = pair("DDOR")
        scope = replace(SCOPE, agreement="Service_Agreement_for_MEX")
        agreement = replace(
            ICD,
            scope=scope,
            mapping=replace(
                ICD.mapping, spacecraft_alias="MEX", spacecraft_id="vehicle-2"
            ),
        )
        key = origin(agreement, request)
        self.assertEqual(key[-1], "MEX-DDOR-Service-Request-0001")
        validator = Validator(INPUTS, agreement)
        source = replace(SOURCE, scope=scope)
        self.assertIn(
            b'serviceReqRef="MEX-Service-Request-0001"',
            validator.validate(package, source).original,
        )
        self.assertIn(
            "missing origin",
            str(
                self.rejects(Code.HOLD, import_spdf, validator, package, source, [key])
            ),
        )

    def test_exact_origin(self):
        unrelated = [
            (replace(SCOPE, agreement="other"), *KEY[1:]),
            (replace(SCOPE, peer="other"), *KEY[1:]),
            (replace(SCOPE, environment=Environment.OPERATIONAL), *KEY[1:]),
            (SCOPE, "partner", *KEY[2:]),
            (SCOPE, "ESOC", "vehicle-2", KEY[-1]),
            (*KEY[:-1], "Request-123456"),
            (*KEY[:-1], KEY[-1].lower()),
        ]
        self.assertEqual(self.read(origins=[*unrelated, KEY]).key, KEY)
        for origins in ([], unrelated, [KEY, KEY]):
            self.rejects(Code.HOLD, self.read, SPDF, SOURCE, origins)
        self.rejects(Code.SOURCE, self.read, SPDF.replace(b'"XMM"', b'"MEX"'))
        self.rejects(
            Code.HOLD, self.read, SPDF.replace(b'"XMM-Service-Request-0001"', b'""')
        )

    def test_usage_and_markings(self):
        op = SPDF.replace(b"INTERFACE-TEST", b"OPERATIONAL").replace(
            b"servicePkgUsage=", b'securityClassification="restricted" servicePkgUsage='
        )
        scope = replace(SCOPE, environment=Environment.OPERATIONAL)
        validator = Validator(INPUTS, replace(ICD, scope=scope))
        source = replace(SOURCE, scope=scope)
        keys = [(scope, *KEY[1:])]
        result = import_spdf(validator, op, source, keys)
        self.assertEqual(result.classification, "restricted")
        self.assertEqual(result.record.source.markings, ("internal",))
        self.assertEqual(result.usage, "OPERATIONAL")
        self.rejects(Code.ENVIRONMENT, self.read, op)
        self.rejects(Code.ENVIRONMENT, import_spdf, validator, SPDF, source, keys)
        other = SPDF.replace(b"INTERFACE-TEST", b"OTHER")
        self.rejects(Code.ENVIRONMENT, self.read, other)
        self.rejects(Code.ENVIRONMENT, import_spdf, validator, other, source, keys)

    def test_zero_and_many(self):
        self.assertEqual(self.read(SPDF.replace(ROW, b"")).packages, ())
        self.rejects(Code.HOLD, self.read, SPDF.replace(ROW, ROW * 2))
        one = ROW.replace(
            b"<servicePkg ", b'<servicePkg servicePackageStatus="SCHEDULED" '
        )
        two = (
            ROW.replace(b"<servicePkg ", b'<servicePkg servicePackageStatus="UNKNOWN" ')
            .replace(b"Package-0001", b"Package-0002")
            .replace(b"NNO2", b"NNO3")
            .replace(END, b"2021-183T12:00:00Z")
        )
        result = self.read(SPDF.replace(ROW, one + two))
        first, second = result.packages
        self.assertNotEqual(first.identifier, second.identifier)
        self.assertEqual((first.aperture, second.aperture), ("NNO2", "NNO3"))
        self.assertEqual((first.status, second.status), ("SCHEDULED", "UNKNOWN"))
        self.assertEqual(first.end.ns - second.end.ns, 4 * 3600 * NS)
        for package, role in (
            (first, Relationship.COMPLEMENTARY),
            (second, Relationship.BACKUP),
        ):
            manifest = Manifest(result.handle(package), role, PINS)
            self.assertEqual(
                resolve(result, package, manifest, DEFINITIONS).manifest.relationship,
                role,
            )
            self.rejects(
                Code.HOLD,
                resolve,
                result,
                package,
                replace(manifest, relationship=Relationship.SINGLE),
                DEFINITIONS,
            )
        self.rejects(Code.HOLD, resolve, result, first, manifest, DEFINITIONS)

    def test_time_and_header(self):
        header = SPDF.replace(
            b"servicePkgUsage=",
            b'startTime="' + START + b'" endTime="' + END + b'" servicePkgUsage=',
        )
        row = self.read(header, uncertainty=5).packages[0]
        self.assertEqual(
            Interval.track(row.start, row.end),
            Interval(row.start.ns + 5, row.end.ns - 5),
        )
        self.rejects(Code.HOLD, self.read, header.replace(START, END, 1))
        self.rejects(Code.HOLD, self.read, SPDF.replace(END, START))
        self.rejects(Code.HOLD, self.read, SPDF, SOURCE, [KEY], 72000 * NS)
        self.rejects(Code.TIME, self.read, SPDF.replace(START, b"2021-366T00:00:00Z"))
        row = self.read(uncertainty=None).packages[0]
        self.rejects(Code.HOLD, Interval.track, row.start, row.end)

    def test_unsupported(self):
        self.rejects(
            Code.XSD, self.read, SPDF.replace(b"beginningOfTrack=", b"unknown=")
        )
        self.rejects(Code.HOLD, self.read, SPDF.replace(b'apertureRef="NNO2"', b""))
        self.rejects(
            Code.PROFILE,
            self.read,
            SPDF.replace(b"onlineSrvPkgType1", b"onlineSrvPkgType2"),
        )
        self.rejects(
            Code.XSD,
            self.read,
            SPDF.replace(
                b"</onlineSrvPkgType1>", b"<abstractModESeqParm/></onlineSrvPkgType1>"
            ),
        )

    def test_full_snapshot_updates(self):
        old = self.read()
        new_source = replace(SOURCE, exchange_id="exchange-2")
        self.assertIs(reconcile(old, self.read(source=new_source)), old)
        self.rejects(Code.HOLD, reconcile, old, self.read(uncertainty=None))
        later = SPDF.replace(b"21:38:00", b"21:38:02")
        revision = later.replace(b'version="1"', b'version="2"')
        new = self.read(revision, new_source)
        self.assertIs(reconcile(old, new), new)
        unversioned = self.read(SPDF.replace(b'version="1"', b""))
        self.rejects(Code.HOLD, reconcile, unversioned, new)
        self.rejects(Code.XSD, self.read, SPDF.replace(b'version="1"', b'version="0"'))
        self.rejects(Code.HOLD, reconcile, new, old)
        for incoming in (
            self.read(revision),
            self.read(later, new_source),
            self.read(later.replace(b'version="1"', b'version="3"'), new_source),
            self.read(later.replace(b'version="1"', b""), new_source),
            self.read(revision, new_source, uncertainty=2 * NS),
            self.read(revision, new_source, uncertainty=None),
            self.read(SPDF.replace(b"NNO2", b"NNO3"), new_source),
            self.read(source=replace(new_source, markings=())),
        ):
            self.rejects(Code.HOLD, reconcile, old, incoming)

    def test_reproduce_type1(self):
        result = self.read()
        package = result.packages[0]
        manifest = Manifest(
            result.handle(package),
            Relationship.SINGLE,
            (
                replace(PINS[0], overrides=(("link.rate", "2"),)),
                replace(PINS[1], overrides=(("link.offset", "12"),)),
                *PINS[2:],
            ),
        )
        config = resolve(result, package, manifest, DEFINITIONS)
        params = dict(config.parameters)
        self.assertEqual(dict(params[PROFILE]), {"link.rate": "2", "antenna.band": "S"})
        self.assertEqual(dict(params[EVENTS]), {"link.offset": "12"})
        self.assertEqual(dict(params[TRAJECTORY]), {"orbit.ephemeris": "xyz"})
        self.assertEqual(
            config.parameters,
            resolve(
                result,
                package,
                replace(manifest, pins=manifest.pins[::-1]),
                DEFINITIONS,
            ).parameters,
        )
        for key in DEFINITIONS:
            missing = DEFINITIONS.copy()
            missing.pop(key)
            self.rejects(Code.HOLD, resolve, result, package, manifest, missing)
            self.rejects(
                Code.HOLD,
                resolve,
                result,
                package,
                manifest,
                DEFINITIONS | {key: b'{"x":"y"}'},
            )
        for pins in (
            PINS[1:],
            (*PINS, PINS[0]),
            (replace(PINS[0], overrides=(("absent", "2"),)), *PINS[1:]),
            (replace(PINS[0], overrides=(("link.rate", "2"),) * 2), *PINS[1:]),
            (
                *PINS[:2],
                replace(PINS[2], overrides=(("orbit.ephemeris", "new"),)),
                PINS[3],
            ),
        ):
            self.rejects(
                Code.HOLD,
                resolve,
                result,
                package,
                replace(manifest, pins=pins),
                DEFINITIONS,
            )
        for malformed in (b'{"link.rate":"1","link.rate":"2"}', b'{"link.rate":'):
            pins = (Pin(PROFILE, sha256(malformed).digest()), *PINS[1:])
            self.rejects(
                Code.HOLD,
                resolve,
                result,
                package,
                replace(manifest, pins=pins),
                DEFINITIONS | {PROFILE: malformed},
            )

    def test_override_shape(self):
        result = self.read()
        package = result.packages[0]

        def resolve_with(overrides):
            pins = (replace(PINS[0], overrides=overrides), *PINS[1:])
            manifest = Manifest(result.handle(package), Relationship.SINGLE, pins)
            return dict(resolve(result, package, manifest, DEFINITIONS).parameters)

        self.assertEqual(dict(resolve_with(())[PROFILE])["link.rate"], "1")
        self.assertEqual(
            dict(resolve_with((("link.rate", "2"),))[PROFILE]),
            {"link.rate": "2", "antenna.band": "S"},
        )
        for overrides in (
            ({"link.rate": "2", "antenna.band": "S"},),
            ({"link.rate": "2"},),
            {"link.rate": "2"},
            (("link.rate",),),
            (("link.rate", "2", "extra"),),
            None,
            (["link.rate", "2"],),
            [("link.rate", "2")],
            ("ab",),
        ):
            with self.subTest(overrides=overrides):
                self.rejects(Code.HOLD, resolve_with, overrides)

    def test_override_short_key_and_atomicity(self):
        result = self.read()
        package = result.packages[0]
        raw = b'{"a":"original","link.rate":"1"}'
        definitions = DEFINITIONS | {PROFILE: raw}
        pin = Pin(PROFILE, sha256(raw).digest())

        def resolve_with(overrides):
            pins = (replace(pin, overrides=overrides), *PINS[1:])
            manifest = Manifest(result.handle(package), Relationship.SINGLE, pins)
            return dict(resolve(result, package, manifest, definitions).parameters)

        self.assertEqual(dict(resolve_with((("a", "b"),))[PROFILE])["a"], "b")
        for overrides in (
            ("ab",),
            (("link.rate", "2"), "ab"),
            (("link.rate", "2"), ("a", " ")),
            (("a", 2),),
            ((None, "b"),),
            ((" ", "b"),),
        ):
            with self.subTest(overrides=overrides):
                self.rejects(Code.HOLD, resolve_with, overrides)
                self.assertEqual(definitions[PROFILE], raw)
                self.assertEqual(
                    dict(resolve_with(())[PROFILE]), {"a": "original", "link.rate": "1"}
                )

    def test_multiple_details(self):
        details = b'<onlineSrvPkgType1Details configurationProfileRef="secondary"><ddorScanPatternDetails ddorScanPatternRef="ddor"/></onlineSrvPkgType1Details>'
        result = self.read(
            SPDF.replace(b"</onlineSrvPkgType1>", details + b"</onlineSrvPkgType1>")
        )
        package = result.packages[0]
        self.assertEqual(package.profiles, ((PROFILE[1], ()), ("secondary", ("ddor",))))
        self.assertIn(("ddorScanPatternRef", "ddor"), package.references())
        self.rejects(
            Code.HOLD,
            resolve,
            result,
            package,
            Manifest(result.handle(package), Relationship.SINGLE, PINS),
            DEFINITIONS,
        )
