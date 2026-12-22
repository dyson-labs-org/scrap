"""Authenticated normalized events, plus the actual three ground adapters."""

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

from ground.scrap_ground import mps, spdf
from ground.scrap_ground.model import Environment, GroundError
from ground.scrap_ground.reconciliation import (
    Assignment,
    Child,
    Journal,
    Parent,
    Task,
    Verified,
)
from ground.scrap_ground.reconciliation.schedule import Booking, Package, from_spdf, key
from ground.scrap_ground.time import NS, Instant
from ground.scrap_ground.xml import Validator
from ground.tests import test_mps as plans
from ground.tests import test_smurf as requests
from ground.tests import test_spdf as allocations

T = requests.T
NOW = Instant("start", "clock", T, 0)
TASK = Task(
    "customer",
    "order",
    1,
    "ops",
    "task",
    "image",
    "operator",
    "worker",
    "receiver",
    "task:execute:preview",
    "v3",
    sha256(b"scene").hexdigest(),
    None,
    "service contract",
    "execution-only",
    replacements=1,
)
BOOK = Booking(allocations.KEY, requests.SINGLE, "request-1")
PASS = Package(
    "alpha",
    BOOK.reference,
    "allocation-1",
    "pins",
    (requests.contact(requests.FIRST, 0, 120),),
)
SECOND = replace(PASS, identifier="beta", allocation_ref="allocation-2")
NEXT = replace(PASS, identifier="gamma", allocation_ref="allocation-3")
NEW = Booking(
    (*allocations.KEY[:-1], requests.MULTI.service_req_id), requests.MULTI, "request-2"
)


def proof(task=TASK, name="a", prior=None, refs=(), worker="worker", now=NOW):
    # Transparent stand-ins for the outputs of separate trusted verifiers.
    context = repr((task, name, prior, refs, worker)).encode()
    start = now.ns // NS
    a = Assignment(
        task,
        name,
        prior,
        worker,
        "grant-" + name,
        sha256(context).hexdigest(),
        refs,
        start,
        start + 120,
    )
    return Verified(a, context.hex(), "signed G", "signed Q", "checked service")


class Case(unittest.TestCase):
    scope = requests.SCOPE

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "owner.db"
        self.db = Journal.create(self.path, self.scope)

    def restart(self):
        self.db = Journal(self.path)

    def blocked(self, fn, *args, **kwargs):
        with self.assertRaises(GroundError):
            fn(*args, **kwargs)

    def approved(self, p, now=NOW):
        self.db.approve(p.assignment)
        self.assertEqual(self.db.claim(p, now), "claimed")


class Changes(Case):
    def book(self):
        self.db.propose("Request-123456", "book", replacement=BOOK)
        self.db.provider(1, "Request-123456", "confirmed", (PASS, SECOND))

    def status(self):
        return {k: v["status"] for k, v in self.db.read()["packages"].items()}

    def test_failed_replacement_preserves_confirmed_state_and_blocks_pending(self):
        self.book()
        task = replace(TASK, package="alpha")
        self.db.order(task)
        p = proof(task, refs=self.db.references(NOW))
        self.db.approve(p.assignment)
        self.db.propose("new", "replace-package", "alpha", replacement=NEXT)
        self.restart()
        self.blocked(self.db.claim, p, NOW)
        self.blocked(self.db.provider, 2, "new", "confirmed", (SECOND,))
        self.assertEqual(self.status(), {"alpha": "pending", "beta": "pending"})
        self.db.provider(2, "new", "failed")
        self.assertEqual(self.db.claim(p, NOW), "claimed")
        self.db.propose("op-2", "replace-request", BOOK.reference, replacement=NEW)
        self.blocked(self.db.dispatch, p, lambda: NOW)
        self.db.provider(3, "op-2", "failed")
        self.assertEqual(self.status(), {"alpha": "pending", "beta": "pending"})
        self.assertEqual(self.db.read()["booking"]["reference"], BOOK.reference)

    def test_replace_then_delete_one(self):
        self.book()
        self.db.propose("change", "replace-package", "alpha", replacement=NEXT)
        self.db.provider(2, "change", "confirmed", (NEXT,))
        self.assertEqual(
            self.status(),
            {"alpha": "superseded", "beta": "pending", "gamma": "pending"},
        )
        self.db.propose("delete", "delete-package", "gamma")
        self.db.provider(3, "delete", "confirmed")
        self.assertEqual(
            self.status(),
            {"alpha": "superseded", "beta": "pending", "gamma": "deleted"},
        )
        self.assertEqual(self.db.read()["request"], "active")

    def test_replace_request_preserves_executing_then_late_completion(self):
        self.blocked(self.db.provider, 1, BOOK.reference, "executing", target="alpha")
        self.book()
        self.db.provider(2, BOOK.reference, "executing", target="alpha")
        self.blocked(self.db.propose, "d", "delete-package", "alpha")
        self.db.propose("op-2", "replace-request", BOOK.reference, replacement=NEW)
        self.blocked(self.db.provider, 3, "op-2", "confirmed", (NEXT,))
        self.db.provider(
            3, "op-2", "confirmed", (replace(NEXT, request_ref=NEW.reference),)
        )
        self.assertEqual(
            self.status(),
            {"alpha": "executing", "beta": "superseded", "gamma": "pending"},
        )
        self.blocked(self.db.provider, 4, NEW.reference, "completed", target="alpha")
        self.db.provider(4, BOOK.reference, "completed", target="alpha")
        self.assertEqual(self.status()["alpha"], "completed")
        self.assertEqual(self.db.read()["booking"]["reference"], NEW.reference)

    def test_delete_pending_true(self):
        self.book()
        self.db.provider(2, BOOK.reference, "completed", target="alpha")
        self.blocked(self.db.propose, "d", "delete-package", "alpha")
        self.blocked(
            self.db.propose, "d", "delete-request", BOOK.reference, delete_pending=1
        )
        self.db.propose("d", "delete-request", BOOK.reference, delete_pending=True)
        self.db.provider(3, "d", "confirmed")
        self.assertEqual(self.status(), {"alpha": "completed", "beta": "deleted"})

    def test_delete_pending_false_and_independent_booking(self):
        self.book()
        self.db.propose("d", "delete-request", BOOK.reference, delete_pending=False)
        self.db.provider(2, "d", "confirmed")
        self.assertEqual(self.db.read()["request"], "closed")
        self.db.propose("op-2", "book", replacement=NEW)
        self.blocked(
            self.db.provider,
            3,
            "op-2",
            "confirmed",
            (replace(PASS, identifier="x", request_ref=NEW.reference),),
        )
        self.db.provider(3, "op-2", "confirmed")
        self.blocked(self.db.propose, "x", "delete-package", "alpha")
        self.db.propose("d2", "delete-request", NEW.reference, delete_pending=True)
        self.db.provider(4, "d2", "confirmed")
        self.assertEqual(self.status(), {"alpha": "pending", "beta": "pending"})
        self.db.order(replace(TASK, package="gamma"))
        self.blocked(self.db.references, NOW)

    def test_out_of_order_duplicate_and_conflict(self):
        self.book()
        self.db.order(TASK)
        self.db.approve(proof().assignment)
        self.assertEqual(
            self.db.provider(3, BOOK.reference, "completed", target="alpha"), "gap"
        )
        self.restart()
        self.blocked(self.db.claim, proof(), NOW)
        self.db.provider(2, BOOK.reference, "executing", target="alpha")
        self.db.provider(3, BOOK.reference, "completed", target="alpha")
        self.assertEqual(
            self.db.provider(2, BOOK.reference, "executing", target="alpha"),
            "duplicate",
        )
        self.assertEqual(self.status()["alpha"], "completed")
        self.assertEqual(
            self.db.provider(2, BOOK.reference, "aborted", target="alpha"), "conflict"
        )
        self.restart()
        self.blocked(self.db.claim, proof(), NOW)

    def test_no_implicit_handover(self):
        self.db.propose("Request-123456", "book", replacement=BOOK)
        self.blocked(self.db.provider, 1, "Request-123456", "confirmed", iter((PASS,)))
        extra = requests.contact(requests.FIRST, 60, 120)
        self.blocked(
            self.db.provider,
            1,
            "Request-123456",
            "confirmed",
            (replace(PASS, contacts=(requests.contact(requests.FIRST, 0, 60), extra)),),
        )
        self.assertFalse(self.status())

    def test_original_pass_bounds_and_explicit_confirmation(self):
        self.db.propose("op-2", "book", replacement=NEW)
        task = replace(TASK, package="alpha")
        self.db.order(task)
        hand = replace(
            PASS,
            request_ref=NEW.reference,
            contacts=(
                requests.contact(requests.FIRST, 0, 60),
                requests.contact(requests.SECOND, 59, 120),
            ),
        )
        self.blocked(self.db.references, NOW)
        for bad in (
            requests.contact(requests.SECOND, 50, 120),
            requests.contact(requests.SECOND, 66, 120),
            requests.contact(requests.SECOND, 59, 80),
            requests.contact(requests.SECOND, 59, 150),
        ):
            self.blocked(
                self.db.provider,
                1,
                "op-2",
                "confirmed",
                (replace(hand, contacts=(hand.contacts[0], bad)),),
            )
        self.db.provider(1, "op-2", "confirmed", (hand,))
        refs = self.db.references(NOW)
        self.assertEqual(refs, (NEW.reference, hand.reference))
        self.blocked(self.db.claim, proof(task, refs=refs), NOW)
        self.assertFalse(self.db.read()["eligible"])

    def test_environment_separation(self):
        operational = replace(
            BOOK,
            origin=(
                replace(requests.SCOPE, environment=Environment.OPERATIONAL),
                *BOOK.origin[1:],
            ),
        )
        self.blocked(self.db.propose, "Request-123456", "book", replacement=operational)

    def test_real_smurf_spdf_and_invalid_correlation(self):
        sm = requests.export(requests.SINGLE)
        origin = Booking(
            sm.keys[0],
            requests.SINGLE,
            sm.record.reference("request", requests.SINGLE.service_req_id, "1").hex(),
        )
        validator = Validator(allocations.INPUTS, allocations.ICD)
        xml = allocations.SPDF.replace(
            b"<servicePkg ", b'<servicePkg servicePackageStatus="SCHEDULED" '
        )
        allocation = spdf.import_spdf(
            validator, xml, allocations.SOURCE, sm.keys, error_ns=0
        )
        (row,) = allocation.packages
        manifest = spdf.Manifest(
            allocation.handle(row), spdf.Relationship.SINGLE, allocations.PINS
        )
        packet = from_spdf(origin, allocation, manifest, allocations.DEFINITIONS)
        self.db.propose("Request-123456", "book", replacement=origin)
        self.db.provider(1, "Request-123456", "confirmed", (packet,))
        task = replace(TASK, package=row.identifier)
        self.db.order(task)
        p = proof(task, refs=self.db.references(NOW))
        self.approved(p)
        bad = xml.replace(b"XMM-Service-Request-0001", b"other")
        with self.assertRaisesRegex(GroundError, "missing origin"):
            spdf.import_spdf(validator, bad, allocations.SOURCE, sm.keys, error_ns=0)
        self.db.hold(sha256(bad).hexdigest())
        self.restart()
        self.blocked(self.db.dispatch, p, lambda: NOW)
        self.assertFalse(self.db.read()["eligible"])


BEFORE = replace(NOW, ns=1735689599 * NS)
CUT = replace(BEFORE, ns=BEFORE.ns + NS)
ACTIVITY = key(
    mps.ObjectRef(plans.USER.domain, "ActivityInstance", "activity-A", 1).logical_key
)


def imported(change="baseline", *, alternate=False, exchange=None):
    """Real MPS import. The successor overlaps the last second of the baseline."""
    items = plans.ITEMS
    items = (
        items[: items.index(b"<constraints")] + items[items.index(b"<argumentList>") :]
    )
    old = items.replace(b"<version>2</version>", b"<version>1</version>")
    if change == "baseline":
        raw = plans.PLAN.replace(b"<version>2", b"<version>1").replace(b"<items/>", old)
    else:
        raw = plans.FULL.replace(plans.ITEMS, items)
        # Shift only the plan start, retaining unchanged activity trigger times.
        prefix, body = raw.split(b"<items>")
        prefix = prefix.replace(plans.FIRST, b"2025-01-01T00:00:00.000")
        raw = prefix + b"<items>" + body
        if change == "unchanged":
            raw = raw.replace(items, old).replace(plans.LINEAGE, b"")
        elif change == "deleted":
            raw = (
                raw.replace(items, b"<items/>")
                .replace(
                    plans.ITEM, plans.object_xml("activity-A", 1, "ActivityInstance")
                )
                .replace(b"MODIFIED", b"DELETED")
            )
        elif change == "silent":
            raw = (
                raw.replace(items, old)
                .replace(plans.LINEAGE, b"")
                .replace(b"<argValue>2", b"<argValue>9")
            )
    if alternate:
        raw = raw.replace(b"<isAlternate>false", b"<isAlternate>true")
    source = replace(plans.SOURCE, exchange_id=exchange or change)
    return mps.import_plan(plans.PINS, plans.RECEIVE, source, raw, plans.CATALOG)


class Revisions(Case):
    scope = plans.SCOPE
    task = replace(TASK, activity=ACTIVITY)

    def setUp(self):
        super().setUp()
        self.baseline = imported()
        self.db.order(self.task)
        self.db.select(self.baseline, self.baseline.handle(), error_ns=0)
        self.p = proof(self.task, refs=self.db.references(BEFORE), now=BEFORE)

    def test_effective_time_selection_and_obsolete_pending_work(self):
        successor = imported("modified", alternate=True)
        self.approved(self.p, BEFORE)
        self.blocked(self.db.select, successor, self.baseline.handle(), error_ns=0)
        self.assertEqual(self.db.references(CUT), self.p.assignment.references)
        self.db.select(successor, successor.handle(), error_ns=0)
        self.restart()
        self.assertEqual(self.db.references(BEFORE), self.p.assignment.references)
        self.blocked(self.db.references, replace(CUT, error_ns=1))
        self.assertEqual(self.db.references(CUT)[0], successor.handle().hex())
        self.blocked(self.db.dispatch, self.p, lambda: CUT)
        self.assertFalse(self.db.read()["eligible"])
        self.blocked(self.db.eligible, "a", "release")

    def test_revision_bounds_cover_changed_and_deleted_activities(self):
        for change in ("modified", "deleted"):
            successor = imported(change)
            raw = successor.record.original
            header, revisions = raw.split(b"<revisionList>")
            xml = (
                header
                + b"<revisionList>"
                + revisions.replace(b"2024-", b"2034-").replace(b"2025-", b"2035-")
            )
            future = mps.import_plan(
                plans.PINS, plans.RECEIVE, successor.record.source, xml, plans.CATALOG
            )
            with self.assertRaisesRegex(GroundError, "revision timing"):
                self.db.select(future, future.handle(), error_ns=0)
        self.restart()
        self.assertEqual(self.db.references(CUT), self.p.assignment.references)

    def test_revision_items_follow_planned_start_order(self):
        successor = imported("modified")
        raw = successor.record.original
        item = raw[
            raw.index(b"<plannedActivity>") : raw.index(b"</plannedActivityList>")
        ]
        later = item.replace(b"activity-A", b"activity-B").replace(
            plans.FIRST, b"2025-01-01T00:00:00.000"
        )
        xml = raw.replace(item, item + later)
        revision = raw[raw.index(b"<itemRevision>") : raw.index(b"</itemRevisionList>")]
        addition = revision.replace(b"activity-A", b"activity-B").replace(
            b"MODIFIED", b"NEW"
        )

        def parse(pair):
            return mps.import_plan(
                plans.PINS,
                plans.RECEIVE,
                successor.record.source,
                xml.replace(revision, pair),
                plans.CATALOG,
            )

        wrong = parse(addition + revision)
        with self.assertRaisesRegex(GroundError, "item order"):
            self.db.select(wrong, wrong.handle(), error_ns=0)
        ordered = parse(revision + addition)
        self.assertEqual(
            self.db.select(ordered, ordered.handle(), error_ns=0), "selected"
        )

    def test_deleted_activity_remains_absent(self):
        successor = imported("deleted")
        self.db.select(successor, successor.handle(), error_ns=0)
        self.restart()
        self.blocked(self.db.references, CUT)
        self.assertEqual(
            self.db.select(self.baseline, self.baseline.handle(), error_ns=0),
            "duplicate",
        )
        self.blocked(self.db.references, CUT)

    def test_unchanged_activity_cannot_start_twice(self):
        self.approved(self.p, BEFORE)
        self.db.dispatch(self.p, lambda: BEFORE)
        self.db.success(self.p, BEFORE.ns // NS, "output", "receipt")
        successor = imported("unchanged")
        self.db.select(successor, successor.handle(), error_ns=0)
        later = proof(self.task, "b", "a", self.db.references(CUT), now=CUT)
        self.db.approve(later.assignment)
        self.blocked(self.db.claim, later, CUT)
        self.assertEqual(self.db.claim(self.p, CUT), "success")
        self.blocked(self.db.dispatch, self.p, lambda: CUT)

    def test_revoked_authority_never_reinstated(self):
        self.db.approve(self.p.assignment)
        self.db.revoke(TASK.issuer, "grant-a")
        self.restart()
        silent = imported("silent")
        self.blocked(self.db.select, silent, silent.handle(), error_ns=0)
        old = imported(exchange="stale")
        self.blocked(self.db.select, old, old.handle(), error_ns=0)
        self.assertEqual(
            self.db.select(self.baseline, self.baseline.handle(), error_ns=0),
            "duplicate",
        )
        self.blocked(self.db.claim, self.p, BEFORE)
        wrong = imported("modified", exchange="baseline")
        self.assertEqual(self.db.select(wrong, wrong.handle(), error_ns=0), "conflict")


class Recovery(Case):
    def test_unknown_nonrepeatable_requires_both_fence_and_no_effect(self):
        task = replace(TASK, post_downlink=True)
        self.db.order(task)
        first = proof(task)
        self.approved(first)
        self.db.dispatch(first, lambda: NOW)
        self.restart()
        self.assertEqual(self.db.claim(first, NOW), "unknown")
        self.blocked(self.db.dispatch, first, lambda: NOW)
        backup = proof(task, "b", "a", worker="backup")
        exact = (TASK.input_digest, "backup", "b")
        self.blocked(self.db.approve, backup.assignment, release=exact)
        self.blocked(
            self.db.approve,
            backup.assignment,
            release=("different", "backup", "b"),
            permission=exact,
        )
        self.db.approve(backup.assignment, release=exact, permission=exact)
        self.blocked(self.db.claim, backup, NOW)
        self.db.revoke(TASK.issuer, first.assignment.grant)
        self.restart()
        self.blocked(self.db.claim, backup, NOW)
        self.db.fence("a", "confirmed no future start")
        self.blocked(self.db.claim, backup, NOW)
        self.db.fence("a", "effect ledger: no command and fenced", no_effect=True)
        self.assertEqual(self.db.claim(backup, NOW), "claimed")
        self.db.dispatch(backup, lambda: NOW)
        self.assertEqual(self.db.read()["attempts"]["b"]["prior"], "a")

    def pair(self, dispatch=True):
        task = replace(TASK, post_downlink=True, repeatable=True)
        self.db.order(task)
        p, q = proof(task), proof(task, "b", "a", worker="backup")
        self.approved(p)
        self.db.dispatch(p, lambda: NOW)
        exact = (task.input_digest, "backup", "b")
        self.db.approve(q.assignment, release=exact, permission=exact)
        self.blocked(self.db.claim, q, NOW)
        self.db.fence("a", "exclusive transfer confirmed, prior execution unknown")
        self.assertEqual(self.db.claim(q, NOW), "claimed")
        if dispatch:
            self.db.dispatch(q, lambda: NOW)
        return p, q

    def result(self, p):
        name = p.assignment.attempt
        self.db.success(p, T // NS, "product-" + name, "receipt-" + name)
        self.db.deliver(name, TASK.recipient, "product-" + name, "ack-" + name)

    def test_repeatable_late_duplicate_results(self):
        primary, backup = self.pair()
        self.result(backup)
        self.db.accept("b", "product-b", "buyer")
        self.restart()
        self.result(primary)
        self.result(primary)
        self.db.accept("b", "product-b", "buyer")
        self.blocked(self.db.accept, "a", "product-a", "late")
        self.blocked(self.db.eligible, "b", "payment")
        state = self.db.read()
        self.assertEqual(len(state["accepted"]), 1)
        self.assertEqual(state["head"], "b")
        self.assertEqual(state["attempts"]["a"]["result"]["product"], "product-a")

    def test_late_success_before_backup_start(self):
        primary, backup = self.pair(False)
        self.result(primary)
        self.db.accept("a", "product-a", "buyer")
        self.blocked(self.db.dispatch, backup, lambda: NOW)

    def race(self, fn, candidates):
        def run(p):
            try:
                return fn(Journal(self.path), p)
            except GroundError:
                return "held"

        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(run, candidates))

    def test_competing_claims(self):
        self.db.order(TASK)
        candidates = [proof(), proof(name="b")]
        for p in candidates:
            self.db.approve(p.assignment)
        self.assertCountEqual(
            self.race(lambda db, p: db.claim(p, NOW), candidates), ["claimed", "held"]
        )
        self.restart()
        self.assertEqual(len(self.db.read()["attempts"]), 1)

    def test_competing_acceptances(self):
        for p in self.pair():
            self.result(p)
        self.assertCountEqual(
            self.race(
                lambda db, name: db.accept(name, "product-" + name, "buyer"), "ab"
            ),
            [None, "held"],
        )
        self.restart()
        self.assertEqual(len(self.db.read()["accepted"]), 1)

    def test_paid_eligibility_is_independent(self):
        task = replace(TASK, mode="paid")
        self.db.order(task)
        p = proof(task)
        self.approved(p)
        self.db.dispatch(p, lambda: NOW)
        self.db.success(p, T // NS, "bytes", "receipt")
        self.blocked(self.db.deliver, "a", "other", "bytes", "ack")
        self.blocked(self.db.accept, "a", "bytes", "buyer")
        self.db.deliver("a", TASK.recipient, "bytes", "ack")
        self.blocked(self.db.eligible, "a", "settlement")
        self.db.accept("a", "bytes", "buyer")
        self.assertFalse(self.db.read()["eligible"])
        self.db.eligible("a", "external paid assessment")
        self.assertEqual(len(self.db.read()["eligible"]), 1)

    def test_interrupted_start_preserves_unknown(self):
        self.db.order(TASK)
        p = proof()
        self.approved(p)

        def crash():
            raise RuntimeError("lost power")

        with self.assertRaises(RuntimeError):
            self.db.dispatch(p, crash)
        self.restart()
        self.assertEqual(self.db.claim(p, NOW), "unknown")
        self.blocked(self.db.dispatch, p, lambda: NOW)
        self.blocked(self.db.success, p, T // NS, "output", "receipt")

    def test_start_assertion_cannot_predate_admission(self):
        self.db.order(TASK)
        p = proof()
        admitted = replace(NOW, ns=T + 10 * NS)
        self.approved(p, admitted)
        self.db.dispatch(p, lambda: replace(admitted, error_ns=NS))
        self.restart()
        self.blocked(self.db.success, p, T // NS + 9, "product", "stale")
        self.db.success(p, T // NS + 10, "product", "current")

    def test_dispatch_rejects_clock_rollback(self):
        self.db.order(TASK)
        p = proof()
        self.approved(p, replace(NOW, ns=T + NS))
        self.blocked(self.db.dispatch, p, lambda: NOW)
        self.assertNotIn("start", self.db.read()["attempts"]["a"])

    def test_assignment_binding_and_replacement_budget(self):
        task = replace(TASK, replacements=0)
        self.db.order(task)
        p = proof(task)
        self.db.approve(p.assignment)
        for other in (
            replace(p.assignment, executor="other"),
            replace(p.assignment, grant="unassigned"),
            replace(p.assignment, task=replace(task, mode="paid")),
            replace(p.assignment, task=replace(task, recipient="other")),
        ):
            self.blocked(self.db.claim, replace(p, assignment=other), NOW)
        self.assertEqual(self.db.claim(p, NOW), "claimed")
        self.db.fence("a", "never started")
        for prior, name in ((None, "b"), ("a", "c")):
            newer = proof(task, name, prior)
            self.db.approve(newer.assignment)
            self.blocked(self.db.claim, newer, NOW)

    def test_rollback_and_missing_storage(self):
        self.db.order(TASK)
        p = proof()
        self.db.approve(p.assignment)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "CREATE TRIGGER fault BEFORE INSERT ON history BEGIN SELECT RAISE(ABORT,'full'); END"
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.claim(p, NOW)
        self.restart()
        self.assertFalse(self.db.read()["attempts"])
        with self.assertRaises(sqlite3.OperationalError):
            Journal(self.path.with_name("missing")).read()

    def test_revocation_and_clock_uncertainty(self):
        self.db.order(TASK)
        p = proof()
        self.db.approve(p.assignment)
        deadline = replace(NOW, ns=T + 120 * NS)
        self.blocked(self.db.claim, p, deadline)
        self.blocked(
            self.db.claim, p, replace(deadline, ns=deadline.ns - 1, error_ns=1)
        )
        self.assertEqual(self.db.claim(p, NOW), "claimed")
        self.db.revoke(TASK.issuer, p.assignment.grant)
        self.restart()
        self.blocked(self.db.dispatch, p, lambda: NOW)
        self.assertNotIn("start", self.db.read()["attempts"]["a"])

    def test_cross_revision_and_conflicting_replay(self):
        self.db.order(TASK)
        p = proof()
        self.approved(p)
        self.db.dispatch(p, lambda: NOW)
        self.blocked(self.db.claim, replace(p, request="another"), NOW)
        changed = replace(
            TASK,
            revision=2,
            task="new",
            deliverable="new-image",
        )
        self.db.order(changed)
        self.restart()
        self.blocked(self.db.order, TASK)
        newer = proof(changed, "b")
        self.blocked(
            self.db.approve, replace(newer.assignment, grant=p.assignment.grant)
        )
        self.db.approve(newer.assignment)
        self.db.fence("a", "stopped")
        self.blocked(self.db.claim, newer, NOW)
        self.db.fence("a", "no prior execution and stopped", no_effect=True)
        self.assertEqual(self.db.claim(newer, NOW), "claimed")

    def test_new_revision_cannot_rename_backup_or_refill_attempts(self):
        task = replace(TASK, post_downlink=True, repeatable=True)
        self.db.order(task)
        first = proof(task)
        self.approved(first)
        self.db.dispatch(first, lambda: NOW)
        self.db.fence("a", "no future start")
        self.restart()
        revised = replace(task, revision=2, task="second", deliverable="new")
        self.blocked(self.db.order, replace(revised, primary="backup"))
        self.blocked(self.db.order, replace(revised, replacements=2))
        self.db.order(revised)
        backup = proof(revised, "b", worker="backup")
        self.blocked(self.db.approve, backup.assignment)
        exact = (revised.input_digest, "backup", "b")
        self.blocked(self.db.approve, backup.assignment, release=exact)
        self.db.approve(backup.assignment, release=exact, permission=exact)
        self.assertEqual(self.db.claim(backup, NOW), "claimed")
        self.db.dispatch(backup, lambda: NOW)
        self.db.fence("b", "no future start")
        third = replace(task, revision=3, task="third", deliverable="third-image")
        self.db.order(third)
        another = proof(third, "c")
        self.db.approve(another.assignment)
        self.blocked(self.db.claim, another, NOW)

    def test_revision_cannot_strip_schedule_or_change_authority(self):
        self.db.order(replace(TASK, package="alpha", activity=ACTIVITY))
        newer = replace(
            TASK,
            revision=2,
            task="second",
            deliverable="new",
            package="beta",
            activity=ACTIVITY,
        )
        for invalid in (
            replace(newer, package=None),
            replace(newer, activity=None),
            replace(newer, activity="other"),
            replace(newer, issuer="other"),
            replace(newer, package=None, activity=None, post_downlink=True),
        ):
            self.blocked(self.db.order, invalid)
        self.db.order(newer)
        self.blocked(self.db.references, NOW)

    def test_zero_budget_blocks_repeatable_retry_under_new_revision(self):
        task = replace(TASK, post_downlink=True, repeatable=True, replacements=0)
        self.db.order(task)
        first = proof(task)
        self.approved(first)
        self.db.dispatch(first, lambda: NOW)
        self.db.fence("a", "no future start")
        revised = replace(task, revision=2, task="second", deliverable="new")
        self.db.order(revised)
        self.restart()
        retry = proof(revised, "b")
        self.db.approve(retry.assignment)
        with self.assertRaisesRegex(GroundError, "budget"):
            self.db.claim(retry, NOW)

    def test_revision_cannot_promote_repeatability(self):
        task = replace(TASK, post_downlink=True)
        self.db.order(task)
        newer = replace(task, revision=2, task="second", deliverable="new")
        self.blocked(self.db.order, replace(newer, repeatable=True))
        self.blocked(self.db.order, replace(newer, post_downlink=False))

    def test_delegation_attenuation_and_exclusive_transfer(self):
        root = Parent(
            "operator", "subject", "worker", "grant-a", "fixed scope", 1, 5, 1
        )
        child = Child(
            "subject", "next", "worker", "leaf", "fixed scope", 2, 4, "grant-a"
        )
        self.blocked(self.db.transfer, replace(root, max_depth=0), child, "fence")
        self.blocked(self.db.transfer, root, child, "")
        for bad in (
            replace(child, deadline=6),
            replace(child, executor="other"),
            replace(child, issuer="unrelated"),
            replace(child, scope="wider"),
            replace(child, parent="missing"),
        ):
            self.blocked(self.db.transfer, root, bad, "fence")
        self.db.transfer(root, child, "exclusive owner")
        self.restart()
        self.blocked(self.db.transfer, root, replace(child, grant="other"), "fence")
        self.db.order(TASK)
        self.blocked(self.db.approve, proof().assignment)
