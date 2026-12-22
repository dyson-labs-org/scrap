import os
import shutil
import unittest
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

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
from ground.scrap_ground.xml import CSSM_DIR, MAX_BYTES, Validator, _parser

INPUTS = Path(os.environ["SCRAP_SCHEMA_DIR"])
TESTS = Path(__file__).resolve().parent
PLAN = (TESTS.parents[1] / "test-vectors/ccsds/plan.xml").read_bytes()
SMURF = (INPUTS / CSSM_DIR / "Example-902x09b01-SrvPkgReq-DDOR.xml").read_bytes()
SPDF = (
    INPUTS
    / CSSM_DIR
    / "Example-902x04b01-SPDF_for_Example-902x09b01-SrvPkgReq-DDOR.xml"
).read_bytes()
SCOPE = Scope("peer", "Service_Agreement_for_MEX", "test-mission", Environment.TEST)
SOURCE = AuthenticatedSource(SCOPE, "delivery-1", ("restricted",))
SELECTION = Selection(
    "scrap-ground/1", Role.CONSUMER, Family.PLAN, "529.1-B-1", "MPSFileFormats-1.0"
)
ICD = Agreement(SCOPE, SELECTION, "retention-1", default_time_system="UTC")


def cssm(family):
    role, edition = (
        (Role.OUTPUT, "902.9-B-1")
        if family == Family.SMURF
        else (Role.INPUT, "902.4-B-1")
    )
    selected = Selection(
        "scrap-ground/1", role, family, edition, "SANA_Release-20260526"
    )
    return Validator(
        INPUTS,
        Agreement(SCOPE, selected, "retention-1", Mapping("ESOC", "MEX", "vehicle-1")),
    )


class XMLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = Validator(INPUTS, ICD)
        cls.request = cssm(Family.SMURF)
        cls.package = cssm(Family.SPDF)

    def rejects(self, code, function, *args):
        with self.assertRaises(GroundError) as caught:
            function(*args)
        self.assertEqual(caught.exception.code, code)

    def test_ddor_is_structural_only(self):
        a = self.request.validate(SMURF, SOURCE)
        b = self.package.validate(SPDF, replace(SOURCE, exchange_id="delivery-2"))
        self.assertIn(b'serviceReqID="MEX-DDOR-Service-Request-0001"', a.original)
        self.assertIn(b'serviceReqRef="MEX-Service-Request-0001"', b.original)
        self.assertNotEqual(a.digest, b.digest)

    def test_mps_and_retained_identity(self):
        for family, role, name in [
            (Family.REQUEST, Role.PRODUCER, "request.xml"),
            (Family.RESPONSE, Role.CONSUMER, "response.xml"),
        ]:
            selection = replace(SELECTION, family=family, role=role)
            validator = Validator(INPUTS, replace(ICD, selection=selection))
            validator.validate((TESTS / "fixtures" / name).read_bytes(), SOURCE)
        record = self.plan.validate(PLAN, SOURCE)
        self.assertEqual(record.original, PLAN)
        self.assertEqual(record.digest, sha256(PLAN).digest())
        self.assertEqual(record.source, SOURCE)
        self.assertEqual(record.agreement.retention_policy, "retention-1")
        handle = record.reference("plan", "plan-41", "2")
        self.assertEqual(len(handle), 32)
        self.assertNotEqual(handle, record.reference("plan", "plan-41", "3"))
        self.assertNotEqual(handle, record.reference("plan", "PLAN-41", "2"))

    def test_reference_needs_concrete_mps_version(self):
        record = self.plan.validate(PLAN, SOURCE)
        for version in ("0", "00", "latest", " 0 ", "4294967296"):
            with self.subTest(version=version):
                self.rejects(Code.HOLD, record.reference, "plan", "plan-41", version)

    def test_mps_argument_namespaces(self):
        raw = (TESTS / "fixtures" / "request.xml").read_bytes()
        end = b"</activityDefinition>"
        self.assertEqual(raw.count(end), 1)

        def request(value):
            return raw.replace(
                end,
                end + b"<argSpecList><argSpec><argName>scale</argName>"
                b"<argSpecValueList>" + value + b"</argSpecValueList>"
                b"</argSpec></argSpecList>",
            )

        for role in (Role.PRODUCER, Role.CONSUMER):
            selection = replace(SELECTION, family=Family.REQUEST, role=role)
            validator = Validator(INPUTS, replace(ICD, selection=selection))
            scalar = request(b"<argSpecValue>2</argSpecValue>")
            self.assertEqual(validator.validate(scalar, SOURCE).original, scalar)
            typed = request(
                b'<argSpecValue xmlns:mal="urn:ccsds:schema:mo:mal" '
                b'xmlns:unused="urn:example:unused" xsi:type="mal:Identifier">'
                b"2</argSpecValue>"
            )
            aliased = (
                typed.replace(b"xmlns:mps=", b"xmlns:plan=")
                .replace(b"mps:", b"plan:")
                .replace(b"xmlns:xsi=", b"xmlns:instance=")
                .replace(b"xsi:", b"instance:")
            )
            record = validator.validate(aliased, SOURCE)
            self.assertEqual(record.original, aliased)
            self.assertEqual(record.digest, sha256(aliased).digest())
            for kind, value in (
                (
                    "nested cross-family element",
                    (
                        b'<argSpecValue><wrapper><scale xmlns="urn:ccsds:schema:cssm">'
                        b"2</scale></wrapper></argSpecValue>"
                    ),
                ),
                (
                    "element",
                    (
                        b'<argSpecValue><p:scale xmlns:p="urn:example:partner">'
                        b"2</p:scale></argSpecValue>"
                    ),
                ),
                (
                    "attribute",
                    (
                        b'<argSpecValue xmlns:p="urn:example:partner" '
                        b'p:unit="px">2</argSpecValue>'
                    ),
                ),
            ):
                with self.subTest(role=role, kind=kind):
                    self.rejects(
                        Code.NAMESPACE, validator.validate, request(value), SOURCE
                    )

    def test_cssm_descendant_namespaces(self):
        for family, validator, raw in (
            (Family.SMURF, self.request, SMURF),
            (Family.SPDF, self.package, SPDF),
        ):
            with self.subTest(family=family):
                # Both tagged examples carry an unused XMI prefix and an inert hint.
                aliased = raw.replace(b"xmlns:xsi=", b"xmlns:i=").replace(
                    b"xsi:schemaLocation=", b"i:schemaLocation="
                )
                self.assertNotEqual(aliased, raw)
                record = validator.validate(aliased, SOURCE)
                self.assertEqual(record.original, aliased)
                self.assertEqual(record.digest, sha256(aliased).digest())
                foreign = raw.replace(
                    b"originatingOrganization=",
                    b'xmlns:p="urn:ccsds:schema:mo:mps" p:originatingOrganization=',
                )
                self.rejects(Code.NAMESPACE, validator.validate, foreign, SOURCE)

    def test_profile_and_namespace(self):
        for changed in (
            {"edition": "529.1-B-2"},
            {"role": Role.INPUT},
            {"profile": "scrap-ground/2"},
            {"release": "latest"},
        ):
            self.rejects(
                Code.PROFILE,
                Validator,
                INPUTS,
                replace(ICD, selection=replace(SELECTION, **changed)),
            )
        altered = SMURF.replace(
            b"urn:ccsds:schema:cssm", b"urn:ccsds:schema:cssm:1.0.0"
        )
        self.rejects(Code.NAMESPACE, self.request.validate, altered, SOURCE)
        self.rejects(Code.ROOT, self.package.validate, SMURF, SOURCE)
        self.rejects(
            Code.XSD,
            self.plan.validate,
            PLAN.replace(b"RELEASED", b"UNREGISTERED"),
            SOURCE,
        )
        self.rejects(Code.XML, self.plan.validate, b"<", SOURCE)

    def test_transfer_and_markings(self):
        self.rejects(Code.SOURCE, self.plan.validate, PLAN, None)
        self.rejects(Code.SOURCE, Validator, INPUTS, None)
        self.rejects(Code.SOURCE, Validator, INPUTS, replace(ICD, mapping="MEX"))
        other = replace(SCOPE, environment=Environment.OPERATIONAL)
        self.rejects(
            Code.ENVIRONMENT, self.plan.validate, PLAN, replace(SOURCE, scope=other)
        )
        self.rejects(
            Code.SOURCE,
            self.plan.validate,
            PLAN,
            replace(SOURCE, scope=replace(SCOPE, peer="other")),
        )
        self.rejects(
            Code.SOURCE,
            self.package.validate,
            SPDF.replace(b'"MEX"', b'"unknown"'),
            SOURCE,
        )
        self.rejects(
            Code.ENVIRONMENT,
            self.request.validate,
            SMURF.replace(b'"TEST"', b'"OPERATIONAL"'),
            SOURCE,
        )
        for marker in (b"OTHER", b"OPERATIONAL"):
            self.rejects(
                Code.ENVIRONMENT,
                self.package.validate,
                SPDF.replace(b"INTERFACE-TEST", marker),
                SOURCE,
            )
        op = Validator(INPUTS, replace(ICD, scope=other))
        self.rejects(Code.ENVIRONMENT, op.validate, PLAN, replace(SOURCE, scope=other))
        op.validate(
            PLAN.replace(b">TEST<", b">OPERATIONAL<"), replace(SOURCE, scope=other)
        )

    def test_time_system(self):
        self.rejects(
            Code.SYSTEM, Validator, INPUTS, replace(ICD, default_time_system=None)
        )
        bad = PLAN.replace(
            b"</information>", b"<timeSystem>TAI</timeSystem></information>"
        )
        self.rejects(Code.SYSTEM, self.plan.validate, bad, SOURCE)

    def test_dependency_integrity(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(INPUTS / "mps", root / "mps")
            dependency = root / "mps/MALDataTypes.xsd"
            dependency.unlink()
            self.rejects(Code.SCHEMA, Validator, root, ICD)
            dependency.write_bytes(b"changed")
            self.rejects(Code.SCHEMA, Validator, root, ICD)

    def test_forbidden_resources(self):
        for url in ("https://example.invalid/a.xsd", "file:///unapproved.xsd"):
            for tag in ("import", "include"):
                schema = (
                    f'<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:test">'
                    f'<xs:{tag} schemaLocation="{url}"/></xs:schema>'
                ).encode()
                with self.assertRaises(etree.XMLSchemaParseError):
                    etree.XMLSchema(etree.fromstring(schema, _parser({})))
            injected = f'<!DOCTYPE x [<!ENTITY e SYSTEM "{url}">]><x>&e;</x>'.encode()
            self.rejects(Code.UNSAFE, self.plan.validate, injected, SOURCE)
        self.rejects(
            Code.UNSAFE,
            self.plan.validate,
            b'<include xmlns="http://www.w3.org/2001/XInclude" href="file:///denied"/>',
            SOURCE,
        )
        # Hints cannot change which schema is used.
        self.request.validate(
            SMURF.replace(b"902x09b01-SMURF.xsd", b"https://example.invalid/other.xsd"),
            SOURCE,
        )

    def test_encoding_declaration(self):
        bom = bytes.fromhex("efbbbf")
        self.plan.validate(bom + PLAN.replace(b"UTF-8", b"utf-8"), SOURCE)
        for prefix in (b"", bom):
            for name in (b"ISO-8859-1", b"extension-X"):
                xml = PLAN.replace(b'encoding="UTF-8"', b"encoding = '" + name + b"'")
                self.rejects(Code.UNSAFE, self.plan.validate, prefix + xml, SOURCE)

    def test_size_limits(self):
        for data in [
            b"x" * (MAX_BYTES + 1),
            b"<a>" * 65 + b"</a>" * 65,
            b"<a>" + b"<x/>" * 20000 + b"</a>",
        ]:
            self.rejects(Code.LIMIT, self.plan.validate, data, SOURCE)
