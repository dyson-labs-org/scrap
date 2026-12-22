import os
import unittest
from copy import deepcopy
from dataclasses import dataclass, replace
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
    Role,
    Scope,
    Selection,
)
from ground.scrap_ground.mps import (
    Activity,
    Catalog,
    ObjectRef,
    Request,
    export_request,
    import_plan,
    import_response,
)
from ground.scrap_ground.time import Interval
from ground.scrap_ground.xml import Validator

PINS = Path(os.environ["SCRAP_SCHEMA_DIR"])
FIXTURES = Path(__file__).resolve().parent / "fixtures"
RESPONSE = (FIXTURES / "response.xml").read_bytes()
PLAN = (FIXTURES.parents[2] / "test-vectors/ccsds/plan.xml").read_bytes()
SCOPE = Scope("planner", "plan-icd", "test-mission", Environment.TEST)
SOURCE = AuthenticatedSource(SCOPE, "transfer-2", ("test",))


def agreement(family, role=Role.CONSUMER):
    selection = Selection(
        "scrap-ground/1", role, family, "529.1-B-1", "MPSFileFormats-1.0"
    )
    return Agreement(SCOPE, selection, "retain", default_time_system="UTC")


SEND = agreement(Family.REQUEST, Role.PRODUCER)
READ = agreement(Family.RESPONSE)
RECEIVE = agreement(Family.PLAN)
USER = ObjectRef(("test-mission",), "PlanningUser", "test-requester", 1)
DEFINITION = ObjectRef(USER.domain, "ActivityDefinition", "image-preview", 3)
INSTANCE = ObjectRef(USER.domain, "RequestInstance", "planning-request-93", 1)
PRIOR = ObjectRef(USER.domain, "Plan", "plan-41", 1)
CATALOG = Catalog(SCOPE, frozenset((USER, DEFINITION, INSTANCE, PRIOR)))
ACTIVITY = Activity(DEFINITION, (("scale", "2"),))
REQUEST = Request("preview-07", "year-end", USER, "Test & preview", (ACTIVITY,))
VALIDITY = Interval.grant_seconds(1735689599, 1735689601)


def send(request=REQUEST, icd=SEND):
    return export_request(PINS, icd, SOURCE, request, CATALOG)


def response(raw=RESPONSE, catalog=CATALOG):
    return import_response(
        PINS, READ, SOURCE, raw, catalog, user_reference=REQUEST.user_reference
    )


def plan(raw=PLAN, catalog=CATALOG):
    return import_plan(PINS, RECEIVE, SOURCE, raw, catalog)


def object_xml(key, version, kind):
    return (
        f"<domainList><domain>test-mission</domain></domainList>"
        f"<area>MPS</area><type>{kind}</type><key>{key}</key><version>{version}</version>"
    ).encode()


FIRST = b"2024-12-31T23:59:59.000"
LAST = b"2025-01-01T00:00:01.000"
OLDER = object_xml("plan-41", 1, "Plan")
ITEM = object_xml("activity-A", 2, "ActivityInstance")
LINEAGE = (
    b"<revisionList><revision><revisedPlan>" + OLDER + b"</revisedPlan>"
    b"<revisionStart>"
    + FIRST
    + b"</revisionStart><revisionEnd>"
    + LAST
    + b"</revisionEnd>"
    b"<itemRevisionList><itemRevision><itemRef>" + ITEM + b"</itemRef>"
    b"<revisionStatus>MODIFIED</revisionStatus></itemRevision></itemRevisionList>"
    b"</revision></revisionList>"
)
ITEMS = (
    b"<items><plannedActivityList><plannedActivity><identity>"
    + ITEM.replace(b"<area>MPS</area><type>ActivityInstance</type>", b"")
    + b"</identity><definition>"
    + object_xml("image-preview", 3, "ActivityDefinition")
    + b"</definition><source>"
    + object_xml("planning-request-93", 1, "RequestInstance")
    + b'</source><constraints xsi:type="mps:TimeConstraint"><time>'
    + FIRST
    + b"</time><timeRef><position>0</position></timeRef></constraints>"
    b"<argumentList><argument><argName>scale</argName><argValueList>"
    b"<argValue>2</argValue></argValueList></argument></argumentList>"
    b'<start xsi:type="mps:TimeTrigger"><time>'
    + FIRST
    + b"</time><triggerTime>"
    + FIRST
    + b'</triggerTime></start><end xsi:type="mps:TimeTrigger"><time>'
    + LAST
    + b"</time><triggerTime>"
    + LAST
    + b"</triggerTime></end>"
    b"</plannedActivity></plannedActivityList></items>"
)
FULL = PLAN.replace(b"<items/>", ITEMS + LINEAGE).replace(
    b"<information>", b"<precursorPlan>" + OLDER + b"</precursorPlan><information>"
)


class FileTests(unittest.TestCase):
    def rejects(self, code, func, *args):
        with self.assertRaises(GroundError) as caught:
            func(*args)
        self.assertEqual(caught.exception.code, code, str(caught.exception))

    def test_one_off(self):
        record = send()
        self.assertEqual(record.digest, sha256(record.original).digest())
        self.assertEqual(
            Validator(PINS, SEND).validate(record.original, SOURCE), record
        )
        root = etree.fromstring(record.original)
        body = root.find("requestFileBody")
        for name, value in {
            "userReference": "preview-07",
            "planningPeriod": "year-end",
            "description": "Test & preview",
            "user/key": USER.key,
            "standingOrder": "false",
            "timeSystem": "UTC",
            ".//activityDefinition/key": DEFINITION.key,
            ".//activityDefinition/version": "3",
            ".//argName": "scale",
            ".//argSpecValue": "2",
        }.items():
            self.assertEqual(body.findtext(name), value)

    def test_bounded_standing_order(self):
        raw = send(replace(REQUEST, validity=VALIDITY, repeat_seconds=1)).original
        for value in (
            b"<standingOrder>true",
            b"mps:ActivityNode",
            b"mps:TemporalRepetition",
            b"<initialTime>" + FIRST,
            b"<end>" + LAST,
            b"<separation>PT1S",
            b"<tolerance>PT0S",
        ):
            self.assertIn(value, raw)

    def test_request_extensions_cannot_disappear(self):
        @dataclass(frozen=True)
        class GeometricActivity(Activity):
            required_elevation: int = 30

        @dataclass(frozen=True)
        class ExclusiveRequest(Request):
            exclusive: bool = True

        @dataclass(frozen=True)
        class LimitedWindow(Interval):
            maximum_duration: int = 1

        class ExtendedTuple(tuple):
            required_order = "sequential"

        class UnitValue(str):
            unit = "px"

        for request in (
            ExclusiveRequest(**vars(REQUEST)),
            replace(REQUEST, activities=(GeometricActivity(**vars(ACTIVITY)),)),
            replace(REQUEST, validity=LimitedWindow(**vars(VALIDITY))),
            replace(REQUEST, activities=ExtendedTuple(REQUEST.activities)),
            replace(REQUEST, critical_constraints=ExtendedTuple()),
        ):
            with self.subTest(request=request):
                self.rejects(Code.HOLD, send, request)
        for args in (
            ExtendedTuple(ACTIVITY.arguments),
            (ExtendedTuple(ACTIVITY.arguments[0]),),
            (("scale", UnitValue("2")),),
        ):
            with self.subTest(args=args):
                item = replace(ACTIVITY, arguments=args)
                self.rejects(Code.HOLD, send, replace(REQUEST, activities=(item,)))

    def test_unrepresentable_request(self):
        for params in (
            {"activities": ()},
            {"critical_constraints": ("visibility",)},
            {"repeat_seconds": 1},
            {"repeat_seconds": True, "validity": VALIDITY},
            {"repeat_seconds": 0, "validity": VALIDITY},
            {"user": INSTANCE},
            {"activities": (replace(ACTIVITY, arguments=ACTIVITY.arguments * 2),)},
            {"activities": (replace(ACTIVITY, arguments=(("scale", 2),)),)},
            {
                "activities": (
                    replace(ACTIVITY, definition=replace(DEFINITION, version=2)),
                )
            },
        ):
            with self.subTest(params=params):
                self.rejects(Code.HOLD, send, replace(REQUEST, **params))
        self.rejects(
            Code.PRECISION, send, replace(REQUEST, validity=Interval(1, 1000000))
        )
        self.rejects(
            Code.SYSTEM, send, REQUEST, replace(SEND, default_time_system="TAI")
        )
        self.rejects(Code.PROFILE, send, REQUEST, agreement(Family.REQUEST))

    def test_response_pending_rejected(self):
        for value in (None, "REQUESTED", "ACCEPTED"):
            raw = RESPONSE.replace(
                b"<status>ACCEPTED</status>",
                f"<status>{value}</status>".encode() if value else b"",
            )
            result = response(raw)
            self.assertEqual(result.status, value)
            self.assertEqual(result.instance, INSTANCE)
            self.assertEqual(result.user_reference, REQUEST.user_reference)
            self.assertEqual(result.output_plans, ())
        result = response(
            RESPONSE.replace(
                b"ACCEPTED</status>",
                b"REJECTED</status>"
                b"<statusInfo>INVALID</statusInfo><errorCode>-8</errorCode>"
                b"<errorInfo>unknown period</errorInfo>",
            )
        )
        self.assertEqual(
            (result.status, result.status_info, result.error_code, result.error_info),
            ("REJECTED", "INVALID", -8, "unknown period"),
        )

    def test_response_revised_alternatives(self):
        before = response()
        outputs = b"".join(
            b"<outputPlanRef>" + object_xml(key, 2, "Plan") + b"</outputPlanRef>"
            for key in ("plan-41", "alternate")
        )
        raw = RESPONSE.replace(
            b"ACCEPTED</status>",
            b"PLANNED</status><outputPlanRefList>" + outputs + b"</outputPlanRefList>",
        ).replace(b"<version>1", b"<version>2")
        revised = response(raw)
        self.assertEqual(revised.instance, replace(INSTANCE, version=2))
        self.assertEqual(
            revised.output_plans,
            (plan().identity, replace(PRIOR, key="alternate", version=2)),
        )
        self.assertEqual(before.instance.version, 1)
        self.rejects(Code.HOLD, response, raw.replace(b"PLANNED", b"REJECTED"))
        self.rejects(Code.HOLD, response, raw.replace(b"preview-07", b"preview-08"))

    def test_reference_context(self):
        domains = b"<domainList><domain>test-mission</domain></domainList>"
        raw = RESPONSE.replace(domains, b"")
        self.rejects(Code.HOLD, response, raw)
        inherited = raw.replace(b"<topic>", domains + b"<topic>")
        self.assertEqual(response(inherited).instance, INSTANCE)
        for extra in (b"<type>Plan</type>", b"<area>MAL</area>", b"<domainList/>"):
            self.rejects(
                Code.HOLD, response, inherited.replace(b"<key>", extra + b"<key>")
            )
        latest = RESPONSE.replace(b"<version>1", b"<version>0")
        self.rejects(Code.HOLD, response, latest)
        self.rejects(
            Code.HOLD, response, latest, replace(CATALOG, latest=(INSTANCE, INSTANCE))
        )
        pinned = response(latest, replace(CATALOG, latest=(INSTANCE,)))
        self.assertEqual(pinned.record.original, latest)
        self.assertEqual(pinned.instance, INSTANCE)
        self.rejects(
            Code.SOURCE,
            response,
            latest,
            replace(CATALOG, scope=replace(SCOPE, peer="other")),
        )

    def test_plan_binding_includes_latest_resolution(self):
        raw = FULL.replace(b"<version>3", b"<version>0")
        self.rejects(Code.HOLD, plan, raw)
        original = plan(raw, replace(CATALOG, latest=(DEFINITION,)))
        changed = replace(DEFINITION, version=4)
        later = plan(
            raw, replace(CATALOG, known=CATALOG.known | {changed}, latest=(changed,))
        )
        self.assertEqual(original.record, later.record)
        self.assertEqual(original.activities[0].definition, DEFINITION)
        self.rejects(Code.HOLD, later.select, original.handle())

    def test_release_selection(self):
        draft = plan(PLAN.replace(b"RELEASED", b"DRAFT"))
        self.rejects(Code.HOLD, draft.select, draft.handle())
        normal = plan()
        alternate = plan(PLAN.replace(b"<isAlternate>false", b"<isAlternate>1"))
        self.assertTrue(alternate.alternate)
        self.rejects(Code.HOLD, alternate.select, normal.handle())
        self.assertEqual(alternate.select(alternate.handle()), alternate.identity)
        self.rejects(Code.XSD, plan, PLAN.replace(b"RELEASED", b"COMPLETED"))

    def test_revision_and_time(self):
        result = plan(FULL)
        self.assertEqual(result.record.original, FULL)
        self.assertEqual(result.precursor, PRIOR)
        self.assertEqual(result.revisions[0].revised_plan, PRIOR)
        (activity,) = result.activities
        self.assertEqual(
            result.revisions[0].changes, ((activity.identity, "MODIFIED"),)
        )
        self.assertEqual(
            (activity.definition, activity.source, activity.arguments),
            (DEFINITION, INSTANCE, ACTIVITY.arguments),
        )
        self.assertEqual(activity.start.planned, activity.required_start)
        self.assertEqual(activity.end.predicted.ns, VALIDITY.end)
        self.assertIsNone(activity.start.predicted.error_ns)
        self.assertEqual(
            plan(
                FULL.replace(b"mps:", b"other:").replace(b"xmlns:mps", b"xmlns:other")
            ).activities,
            result.activities,
        )

    def test_one_current_version_per_activity(self):
        root = etree.fromstring(FULL)
        first = root.find(".//plannedActivity")
        second = deepcopy(first)
        first.getparent().append(second)
        second.find("identity/version").text = "3"
        self.rejects(Code.HOLD, plan, etree.tostring(root))
        second.find("identity/domainList/domain").text = "other"
        self.assertEqual(len(plan(etree.tostring(root)).activities), 2)

    def test_revision_matches_current_by_key_and_version(self):
        wrong = FULL.replace(ITEM, object_xml("activity-A", 1, "ActivityInstance"))
        self.rejects(Code.HOLD, plan, wrong)
        self.rejects(Code.HOLD, plan, wrong.replace(b"MODIFIED", b"DELETED"))
        removed = wrong.replace(b"MODIFIED", b"DELETED").replace(ITEMS, b"<items/>")
        self.assertEqual(plan(removed).activities, ())

    def test_duplicate_changes_per_baseline(self):
        for tag in ("itemRevision", "revision"):
            for status in ("MODIFIED", "NEW"):
                with self.subTest(tag=tag, status=status):
                    root = etree.fromstring(FULL)
                    first = root.find(".//" + tag)
                    second = deepcopy(first)
                    first.getparent().append(second)
                    second.find(".//revisionStatus").text = status
                    self.rejects(Code.HOLD, plan, etree.tostring(root))

    def test_distinct_revision_baselines(self):
        other = replace(PRIOR, key="different")
        catalog = replace(CATALOG, known=CATALOG.known | {other})
        root = etree.fromstring(FULL)
        first = root.find(".//revision")
        second = deepcopy(first)
        first.getparent().append(second)
        second.find("revisedPlan/key").text = other.key
        second.find(".//revisionStatus").text = "NEW"
        result = plan(etree.tostring(root), catalog)
        self.assertEqual([r.revised_plan for r in result.revisions], [PRIOR, other])

    def test_unresolved_or_unsupported_plan(self):
        for raw in (
            FULL.replace(b"image-preview", b"unavailable"),
            FULL.replace(b"MODIFIED", b"DELETED"),
            FULL.replace(b"MODIFIED", b"UNDEFINED"),
            FULL.replace(ITEM, object_xml("activity-B", 2, "ActivityInstance")),
            FULL.replace(b"<triggerTime>" + LAST, b"<triggerTime>" + FIRST),
            FULL.replace(
                ITEMS,
                ITEMS.replace(FIRST, LAST).replace(
                    b"<time>"
                    + LAST
                    + b"</time><triggerTime>"
                    + LAST
                    + b"</triggerTime></end>",
                    b"<time>2025-01-01T00:00:02.000</time><triggerTime>2025-01-01T00:00:02.000</triggerTime></end>",
                ),
            ),
            FULL.replace(b"<version>2", b"<version>0", 1),
            FULL.replace(b"<version>2", b"<version>4", 1),
            FULL.replace(b"<type>RequestInstance</type>", b""),
            FULL.replace(b"planning-request-93", b"another"),
            FULL.replace(b"<isPatchPlan>false", b"<isPatchPlan> 1 "),
            FULL.replace(b"<isAlternate>", b"<resourceList/><isAlternate>"),
            FULL.replace(b"<position>0", b"<position>1"),
            FULL.replace(
                b"<time>" + FIRST + b"</time><timeRef>",
                b"<time>" + LAST + b"</time><timeRef>",
            ),
            FULL.replace(
                b'<start xsi:type="mps:TimeTrigger"><time>'
                + FIRST
                + b"</time><triggerTime>"
                + FIRST
                + b"</triggerTime>",
                b'<start xsi:type="mps:EventTrigger"><time>'
                + FIRST
                + b"</time><triggerEvent>"
                + OLDER
                + b"</triggerEvent><timeOffset>PT0S</timeOffset>",
            ),
        ):
            with self.subTest(digest=sha256(raw).hexdigest()):
                self.rejects(Code.HOLD, plan, raw)
        self.rejects(
            Code.SYSTEM,
            plan,
            FULL.replace(
                b"</information>", b"<timeSystem>TAI</timeSystem></information>"
            ),
        )

    def test_any_type_requires_semantics(self):
        for value in (
            b"<argValue><scale>2</scale></argValue>",
            b'<argValue unit="px">2</argValue>',
            b'<argValue xsi:type="mps:Slider"><position>0</position></argValue>',
        ):
            raw = FULL.replace(b"<argValue>2</argValue>", value)
            Validator(PINS, RECEIVE).validate(raw, SOURCE)
            self.rejects(Code.HOLD, plan, raw)
        self.rejects(
            Code.NAMESPACE,
            plan,
            FULL.replace(b"<argValue>", b'<argValue xmlns:p="urn:p" p:unit="px">'),
        )
