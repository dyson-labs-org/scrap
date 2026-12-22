"""Consume the local Rust example only. Never trust external JSON as verification."""

import json
import sys
import tempfile
from hashlib import sha256
from pathlib import Path

from ground.scrap_ground.model import Environment, GroundError, Scope
from ground.scrap_ground.reconciliation import Assignment, Journal, Task, Verified
from ground.scrap_ground.time import NS, Instant

# Independent operator pins from the approved job. The test contract and
# execution-only service gate are simulated separately from #18 verification.
ORDER = Task(
    "buyer",
    "order",
    1,
    "ops",
    "preview",
    "image",
    "operator",
    "worker",
    "receiver",
    "task:execute:preview",
    "v3",
    sha256(b"archived scene").hexdigest(),
    None,
    "fixture terms",
    "execution-only",
)
EXPECTED = Assignment(
    ORDER,
    "try-1",
    None,
    "worker",
    "root-1",
    "9f57f59088c17948c7bd904e544e93122fe109e67a8e080c10fed8173554383f",
    (),
    105,
    119,
)


def projection(row):
    task = Task(
        row["customer"],
        row["order"],
        row["revision"],
        row["coordinator"],
        row["task"],
        row["deliverable"],
        row["issuer"],
        row["executor"],
        row["recipient"],
        row["operation"],
        row["recipe"],
        row["input_digest"],
        None,
        ORDER.terms,
        ORDER.mode,
    )
    assignment = Assignment(
        task,
        row["attempt"],
        row["predecessor"],
        row["executor"],
        row["grant_id"],
        row["context_digest"],
        (),
        row["start"],
        row["deadline"],
    )
    return Verified(
        assignment, row["context"], row["grant"], row["request"], "fixture service gate"
    )


def check():
    good, other = json.load(sys.stdin)
    now = Instant("110", "simulated", 110 * NS, 0)
    expired = Instant("119", "simulated", 119 * NS, 0)
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "context.db"
        journal = Journal.create(
            path, Scope("ops", "local", "preview", Environment.TEST)
        )
        journal.order(ORDER)
        journal.approve(EXPECTED)
        proof = projection(good)
        for request, clock in ((projection(other), now), (proof, expired)):
            try:
                journal.claim(request, clock)
            except GroundError:
                continue
            raise AssertionError("accepted different signed job or stale request")
        if journal.claim(proof, now) != "claimed":
            raise AssertionError("missing claim")
        journal.dispatch(proof, lambda: now)
        journal.success(proof, good["started_at"], good["product"], good["receipt"])
        if Journal(path).claim(proof, expired) != "success":
            raise AssertionError("historical recovery failed")
    print(
        "Rust context verified, substitution and expiry rejected, assertion recovered after restart"
    )


if __name__ == "__main__":
    check()
