"""Single-owner, offline reference model. Inputs are authenticated projections.

No public wire parser, crypto verifier, worker or settlement implementation.
See ground/RECONCILIATION.md for trust and durability requirements.
"""

import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import asdict, astuple, dataclass
from hashlib import sha256
from pathlib import Path

from ..model import Scope
from ..time import NS, Instant, Interval, Position
from . import schedule
from .schedule import identifiers, key, require


@dataclass(frozen=True)
class Task:
    customer: str
    order: str
    revision: int
    coordinator: str
    task: str
    deliverable: str
    issuer: str
    primary: str
    recipient: str
    operation: str
    recipe: str
    input_digest: str
    configuration: str | None
    terms: str
    mode: str
    # One logical effect per journal, even across order revisions.
    package: str | None = None
    activity: str | None = None
    post_downlink: bool = False
    repeatable: bool = False
    replacements: int = 0

    def __post_init__(self):
        identifiers(
            self.customer,
            self.order,
            self.coordinator,
            self.task,
            self.deliverable,
            self.issuer,
            self.primary,
            self.recipient,
            self.operation,
            self.recipe,
            self.input_digest,
            self.terms,
        )
        for item in (self.package, self.activity, self.configuration):
            if item is not None:
                identifiers(item)
        require(
            type(self.revision) is int and 0 <= self.revision < 2**64,
            "invalid revision",
        )
        require(
            type(self.repeatable) is bool
            and type(self.replacements) is int
            and self.replacements >= 0,
            "invalid retry policy",
        )
        require(self.mode in ("execution-only", "paid"), "unknown mode")
        require(
            type(self.post_downlink) is bool
            and (
                not self.post_downlink
                or (self.package is None and self.activity is None)
            ),
            "only standalone compute reassignment supported",
        )
        require(
            not self.repeatable or self.post_downlink,
            "uncertain retries restricted to compute",
        )


@dataclass(frozen=True)
class Assignment:
    """Coordinator approval, including the expected digest of exact C."""

    task: Task
    attempt: str
    predecessor: str | None
    executor: str
    grant: str
    context_digest: str
    references: tuple[str, ...]
    start: int
    deadline: int

    def __post_init__(self):
        require(
            type(self.references) is tuple and type(self.task) is Task,
            "invalid assignment",
        )
        identifiers(
            self.attempt,
            self.executor,
            self.grant,
            self.context_digest,
            *self.references,
        )
        Interval.grant_seconds(self.start, self.deadline)


@dataclass(frozen=True)
class Verified:
    """Result of independent context AND service checks, never client assertions."""

    assignment: Assignment
    context: str
    grant: str
    request: str
    service_evidence: str

    def __post_init__(self):
        identifiers(self.context, self.grant, self.request, self.service_evidence)
        require(
            sha256(bytes.fromhex(self.context)).hexdigest()
            == self.assignment.context_digest,
            "context digest differs",
        )


def _initial(scope):
    return {
        "scope": key(*astuple(scope)),
        "request": None,
        "booking": None,
        "packages": {},
        "pending": None,
        "operations": [],
        "requests": [],
        "origins": [],
        "allocations": [],
        "events": [],
        "gaps": {},
        "holds": [],
        "plans": [],
        "exchanges": {},
        "tasks": [],
        "assignments": {},
        "grants": {},
        "revoked": [],
        "attempts": {},
        "head": None,
        "accepted": {},
        "eligible": {},
        "delegated": [],
    }


def _active(state):
    require(state["tasks"], "no order")
    return state["tasks"][-1]


def _live(state, assignment, now):
    task = _active(state)
    require(key(task) == key(asdict(assignment.task)), "obsolete task")
    require(
        not any(row["status"] == "success" for row in state["attempts"].values()),
        "prior effect completed",
    )
    require(
        not state["holds"] and not state["gaps"] and not state["pending"],
        "unresolved change",
    )
    require(
        key(task["issuer"], assignment.grant) not in state["revoked"],
        "revoked authority",
    )
    require(
        Interval.grant_seconds(assignment.start, assignment.deadline).position(now)
        == Position.INSIDE,
        "invalid or uncertain start",
    )
    require(
        schedule.references(state, task, now) == list(assignment.references),
        "changed assignment",
    )


def _attempt(state, name):
    require(name in state["attempts"], "unknown attempt")
    return state["attempts"][name]


class Journal:
    """Each transaction appends one complete immutable snapshot, retaining predecessors."""

    def __init__(self, path: Path):
        self.path = path.resolve()

    @classmethod
    def create(cls, path: Path, scope: Scope):
        path.touch(exist_ok=False)
        journal = cls(path)
        with closing(journal._connect()) as db, db:
            db.execute(
                "CREATE TABLE history (seq INTEGER PRIMARY KEY, event TEXT, state TEXT)"
            )
            db.execute(
                "INSERT INTO history VALUES (1, 'created', ?)",
                (json.dumps(_initial(scope)),),
            )
        return journal

    def _connect(self):
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True)
        db.execute("PRAGMA synchronous = FULL")
        return db

    @contextmanager
    def _transaction(self, event=None):
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE" if event else "BEGIN")
            row = db.execute(
                "SELECT state FROM history ORDER BY seq DESC LIMIT 1"
            ).fetchone()
            require(row, "lost journal")
            state = json.loads(row[0])
            yield state
            if event:
                db.execute(
                    "INSERT INTO history(event,state) VALUES (?,?)",
                    (event, json.dumps(state, sort_keys=True, allow_nan=False)),
                )

    def read(self):
        with self._transaction() as state:
            return state

    def hold(self, evidence):
        """Quarantine even pre-projection errors, including failed XML correlation."""
        identifiers(evidence)
        with self._transaction("quarantine") as state:
            state["holds"].append(evidence)

    def propose(
        self, operation, action, target=None, *, replacement=None, delete_pending=None
    ):
        with self._transaction("proposal") as state:
            schedule.propose(
                state, operation, action, target, replacement, delete_pending
            )

    def provider(self, sequence, operation, decision, packages=(), *, target=None):
        """Per-owner authenticated event sequence. Retry a gap after its predecessors."""
        require(type(sequence) is int and sequence > 0, "invalid sequence")
        require(
            type(packages) is tuple
            and all(type(p) is schedule.Package for p in packages),
            "invalid package batch",
        )
        event = key(operation, decision, [asdict(p) for p in packages], target)
        with self._transaction("provider") as state:
            events, gaps = state["events"], state["gaps"]
            if sequence <= len(events) and events[sequence - 1] == event:
                return "duplicate"
            if sequence <= len(events) or gaps.get(str(sequence), event) != event:
                state["holds"].append(key("conflict", sequence, event))
                return "conflict"
            if sequence > len(events) + 1:
                gaps[str(sequence)] = event
                return "gap"
            schedule.provider(state, operation, decision, packages, target)
            gaps.pop(str(sequence), None)
            events.append(event)
            return "applied"

    def select(self, plan, approved: bytes, *, error_ns: int):
        with self._transaction("operator selection") as state:
            exchange = plan.record.source.exchange_id
            stamp = key(plan.handle().hex(), error_ns, asdict(plan.record.source))
            if exchange in state["exchanges"]:
                if state["exchanges"][exchange] != stamp:
                    state["holds"].append(key("conflict", exchange, stamp))
                    return "conflict"
                plan.select(approved)
                return "duplicate"
            schedule.select(state, plan, approved, error_ns)
            state["exchanges"][exchange] = stamp
            return "selected"

    def order(self, task: Task):
        with self._transaction("customer order") as state:
            if state["tasks"]:
                old = _active(state)
                require(
                    (old["customer"], old["coordinator"], old["order"])
                    == (task.customer, task.coordinator, task.order)
                    and task.revision > old["revision"],
                    "wrong order or stale revision",
                )
                # Every revision shares one physical effect. Renaming its task
                # cannot turn a backup into a primary, drop required scheduling,
                # or enlarge the remaining authority to try again.
                require(
                    old["primary"] == task.primary
                    and old["issuer"] == task.issuer
                    and old["post_downlink"] == task.post_downlink
                    and (old["package"] is None or task.package is not None)
                    and (old["activity"] is None or task.activity == old["activity"])
                    and (old["repeatable"] or not task.repeatable)
                    and task.replacements <= old["replacements"],
                    "changed authority or relaxed effect policy",
                )
                require(
                    all(
                        t["task"] != task.task and t["deliverable"] != task.deliverable
                        for t in state["tasks"]
                    ),
                    "reused identifiers",
                )
            state["tasks"].append(asdict(task))

    def references(self, now: Instant):
        with self._transaction() as state:
            return tuple(schedule.references(state, _active(state), now))

    def approve(self, assignment: Assignment, *, release=None, permission=None):
        """Caller authenticates separate release and backup permission for this exact job."""
        with self._transaction("coordinator assignment") as state:
            task = _active(state)
            require(key(task) == key(asdict(assignment.task)), "wrong task")
            grant = key(task["issuer"], assignment.grant)
            require(
                assignment.attempt not in state["assignments"]
                and grant not in state["grants"]
                and grant not in state["revoked"]
                and all(
                    a["approval"]["context_digest"] != assignment.context_digest
                    for a in state["assignments"].values()
                ),
                "reused authority",
            )
            if assignment.executor != task["primary"]:
                # Neither pass handover nor delegation authorizes a compute provider.
                require(
                    task["post_downlink"],
                    "not post-downlink compute",
                )
                expected = (
                    task["input_digest"],
                    assignment.executor,
                    assignment.attempt,
                )
                require(release == expected, "missing exact release")
                require(permission == expected, "missing provider permission")
            state["assignments"][assignment.attempt] = {
                "approval": asdict(assignment),
                "release": release,
                "permission": permission,
            }
            state["grants"][grant] = assignment.attempt

    def revoke(self, issuer, grant):
        identifiers(issuer, grant)
        with self._transaction("issuer revocation") as state:
            state["revoked"].append(key(issuer, grant))

    def fence(self, attempt, evidence, *, no_effect=False):
        """Authoritative prevention of any future start. Timeout is insufficient."""
        identifiers(evidence)
        require(type(no_effect) is bool, "ambiguous effect evidence")
        with self._transaction("executor fence") as state:
            row = _attempt(state, attempt)
            require(row["status"] in ("pending", "unknown"), "terminal attempt")
            row["fence"] = evidence
            if no_effect or row["status"] == "pending":
                row["status"] = "prevented"

    def claim(self, proof: Verified, now: Instant):
        with self._transaction("verified claim") as state:
            a = proof.assignment
            name = a.attempt
            wire = key(asdict(proof))
            if name in state["attempts"]:
                row = _attempt(state, name)
                require(row["verified"] == wire, "conflicting retry")
                return row["status"]
            require(
                name in state["assignments"]
                and key(state["assignments"][name]["approval"]) == key(asdict(a)),
                "unapproved assignment",
            )
            _live(state, a, now)
            prior = state["head"]
            same_task = prior and _attempt(state, prior)["task"] == a.task.task
            require(
                a.predecessor == (prior if same_task else None), "wrong predecessor"
            )
            require(
                len(state["attempts"]) <= a.task.replacements,
                "replacement budget exhausted",
            )
            for row in state["attempts"].values():
                if row["status"] != "prevented":
                    require(
                        row["fence"]
                        and row["status"] == "unknown"
                        and row["repeatable"]
                        and a.task.repeatable,
                        "prior effect unresolved or completed",
                    )
            state["attempts"][name] = {
                "verified": wire,
                "status": "pending",
                "fence": None,
                "task": a.task.task,
                "revision": a.task.revision,
                "repeatable": a.task.repeatable,
                "admitted": asdict(now),
                "prior": prior,
                "result": None,
                "delivery": None,
            }
            state["head"] = name
            return "claimed"

    def dispatch(self, proof: Verified, clock):
        """Simulate a start. A crash after the first commit never permits another start."""
        a = proof.assignment
        with self._transaction("possible dispatch") as state:
            row = _attempt(state, a.attempt)
            require(
                state["head"] == a.attempt
                and row["status"] == "pending"
                and key(asdict(proof)) == row["verified"],
                "not dispatchable",
            )
            row["status"] = "unknown"
        with self._transaction("simulated start") as state:
            row = _attempt(state, a.attempt)
            require(
                state["head"] == a.attempt
                and row["status"] == "unknown"
                and not row["fence"],
                "fenced",
            )
            now = clock()
            _live(state, a, now)
            admitted = row["admitted"]
            # The start cannot predate admission. A later, narrower observation
            # may improve the lower bound, but cannot move it backwards.
            earliest = admitted["ns"] - admitted["error_ns"]
            require(
                now.ns >= admitted["ns"] and now.ns + now.error_ns >= earliest,
                "clock rollback",
            )
            row["earliest_start"] = max(earliest, now.ns - now.error_ns)
            row["start"] = asdict(now)

    def success(self, proof: Verified, started_at, product, receipt):
        """Record independently verified historical evidence under the original attempt."""
        identifiers(product, receipt)
        with self._transaction("executor assertion") as state:
            row = _attempt(state, proof.assignment.attempt)
            require(
                row["status"] in ("unknown", "success")
                and row["verified"] == key(asdict(proof))
                and "start" in row,
                "missing start or wrong request",
            )
            start = row["start"]
            require(
                type(started_at) is int
                and row["earliest_start"] // NS
                <= started_at
                <= (start["ns"] + start["error_ns"]) // NS,
                "unconfirmed start",
            )
            result = {"started_at": started_at, "product": product, "receipt": receipt}
            require(row["result"] in (None, result), "conflicting result")
            row.update(status="success", result=result)

    def deliver(self, attempt, recipient, product, acknowledgment):
        identifiers(acknowledgment)
        with self._transaction("receiver acknowledgment") as state:
            row = _attempt(state, attempt)
            task = state["assignments"][attempt]["approval"]["task"]
            require(
                row["result"]
                and row["result"]["product"] == product
                and task["recipient"] == recipient,
                "wrong delivery",
            )
            require(row["delivery"] in (None, acknowledgment), "conflicting delivery")
            row["delivery"] = acknowledgment

    def accept(self, attempt, product, decision):
        identifiers(decision)
        with self._transaction("customer selection") as state:
            row = _attempt(state, attempt)
            task = state["assignments"][attempt]["approval"]["task"]
            require(
                row["delivery"] and row["result"]["product"] == product,
                "unconfirmed delivery",
            )
            index = key(
                task["customer"], task["order"], task["revision"], task["deliverable"]
            )
            chosen = {"attempt": attempt, "product": product, "evidence": decision}
            require(state["accepted"].get(index, chosen) == chosen, "already accepted")
            state["accepted"][index] = chosen

    def eligible(self, attempt, independent_decision):
        """Record an external paid verifier's decision only. Never release funds."""
        identifiers(independent_decision)
        with self._transaction("settlement verifier") as state:
            _attempt(state, attempt)
            task = state["assignments"][attempt]["approval"]["task"]
            require(not state["holds"] and not state["gaps"], "unresolved evidence")
            require(
                task["mode"] == "paid"
                and any(
                    value["attempt"] == attempt for value in state["accepted"].values()
                ),
                "not eligible",
            )
            require(
                state["eligible"].get(attempt, independent_decision)
                == independent_decision,
                "conflict",
            )
            state["eligible"][attempt] = independent_decision

    def transfer(self, root, child, fence):
        """Reserve both identities for a single verified administrative transfer.

        This separate policy check cannot turn a delegated chain into a direct
        context request. Rust #18 accepts direct roots only.
        """
        identifiers(fence)
        require(
            type(root) is Parent
            and type(child) is Child
            and root.max_depth >= 1
            and root.start <= child.start < child.deadline <= root.deadline
            and root.issuer != root.subject
            and root.subject == child.issuer
            and root.executor == child.executor
            and root.scope == child.scope
            and root.grant == child.parent
            and root.grant != child.grant
            and child.subject not in (root.issuer, root.subject),
            "delegation would widen or change scope",
        )
        with self._transaction("exclusive transfer") as state:
            for link in (root, child):
                grant = key(link.issuer, link.grant)
                require(
                    grant not in state["grants"] and grant not in state["revoked"],
                    "unavailable grant",
                )
                state["grants"][grant] = None
            state["delegated"].append(
                {"root": asdict(root), "child": asdict(child), "fence": fence}
            )


@dataclass(frozen=True)
class Link:
    issuer: str
    subject: str
    executor: str
    grant: str
    # Immutable assignment including capability, constraints, single use and budgets.
    scope: str
    start: int
    deadline: int

    def __post_init__(self):
        identifiers(self.issuer, self.subject, self.executor, self.grant, self.scope)
        Interval.grant_seconds(self.start, self.deadline)


@dataclass(frozen=True)
class Parent(Link):
    max_depth: int = 0

    def __post_init__(self):
        super().__post_init__()
        require(type(self.max_depth) is int and self.max_depth >= 0, "invalid depth")


@dataclass(frozen=True)
class Child(Link):
    parent: str
