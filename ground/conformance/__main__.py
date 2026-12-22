"""Check the v1 assessment and emit a local kit in a new directory."""

import argparse
import io
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from ground.regression import stage
from ground.regression.__main__ import offline

from . import DATA, HERE, ROOT, assessment, digest, verify_pins

RECONCILIATION = (
    "Changes.test_real_smurf_spdf_and_invalid_correlation",
    "Changes.test_out_of_order_duplicate_and_conflict",
    "Revisions.test_revoked_authority_never_reinstated",
    "Recovery.test_repeatable_late_duplicate_results",
)


def witnesses(methods):
    # #23 predates the complete #13 suite. Require named successes independently.
    names = set()
    for case in (
        (ROOT / "ground/regression/required-tests.txt").read_text().splitlines()
    ):
        module, _, test = case.split(".")
        if f"{module}.{test}" in methods:
            names.add("ground.tests." + case)
            methods.remove(f"{module}.{test}")
    if methods:
        raise ValueError(f"unknown evidence tests {sorted(methods)}")
    names.update("ground.tests.test_reconciliation." + test for test in RECONCILIATION)
    suite = unittest.TestLoader().loadTestsFromNames(sorted(names))
    passed = set()

    class Results(unittest.TestResult):
        def addSuccess(self, test):
            passed.add(test.id())

    results = Results()
    suite.run(results)
    if passed != names or not results.wasSuccessful():
        raise ValueError(
            f"missing successful evidence: {sorted(names - passed)} {results.errors} {results.failures}"
        )
    return "".join(f"{name} passed\n" for name in sorted(passed)).encode()


def changed_profile(receive, origin):
    from ground.scrap_ground import spdf
    from ground.scrap_ground.model import Code, GroundError
    from ground.scrap_ground.reconciliation.schedule import Booking, from_spdf
    from ground.tests import test_smurf as out
    from ground.tests import test_spdf as inc

    scheduled = inc.SPDF.replace(
        b"<servicePkg ", b'<servicePkg servicePackageStatus="SCHEDULED" '
    )
    booking = Booking(origin, out.SINGLE, "request-1")

    def normalize(xml):
        allocation = receive(xml)
        (row,) = allocation.packages
        manifest = spdf.Manifest(
            allocation.handle(row), spdf.Relationship.SINGLE, inc.PINS
        )
        return from_spdf(booking, allocation, manifest, inc.DEFINITIONS)

    normalize(scheduled)
    try:
        normalize(scheduled.replace(inc.PROFILE[1].encode(), b"changed"))
    except GroundError as exc:
        if (
            exc.code == Code.HOLD
            and str(exc) == "hold: changed configuration references"
        ):
            return
        raise
    raise ValueError("profile change escaped reconciliation")


def samples():
    from ground.tests import test_mps as mps
    from ground.tests import test_smurf as out
    from ground.tests import test_spdf as inc

    header = replace(out.HEADER, purpose="test", description="offline")
    batch = out.export(out.SINGLE, out.MULTI, header=header)
    validator = inc.Validator(inc.INPUTS, inc.ICD)

    def receive(data):
        return inc.import_spdf(validator, data, inc.SOURCE, batch.keys, error_ns=0)

    allocation = receive(inc.SPDF)
    if allocation.key != batch.keys[0]:
        raise ValueError("unexpected SPDF origin")

    changed_profile(receive, allocation.key)

    # Demonstrate the mandatory-field gaps. A stricter future profile needs review.
    config = replace(out.SINGLE.configuration, event_sequence=None)
    omitted = out.export(replace(out.SINGLE, configuration=config))
    if b"eventSequenceRef=" in omitted.record.original:
        raise ValueError("reassess SMURF 18.1")
    for attr in (
        b'eventSequenceRef="XMM_Event_Sequence_for_New_Norcia"',
        b'version="1"',
    ):
        if inc.SPDF.count(attr) != 1:
            raise ValueError("unrecognized SPDF control")
        receive(inc.SPDF.replace(attr, b""))

    return {
        "batch.xml": batch.record.original,
        "allocation.xml": allocation.record.original,
        "request.xml": mps.send().original,
        "response.xml": mps.response().record.original,
        "plan.xml": mps.plan().record.original,
    }


def build():
    methods = assessment()
    sys.addaudithook(offline)
    report = subprocess.run(
        [sys.executable, "-B", "-m", "ground.regression"],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        check=True,
    )
    files = {"regression.jsonl": report.stdout}
    source = Path(os.environ["SCRAP_SCHEMA_DIR"]).resolve(strict=True)
    with TemporaryDirectory() as tmp:
        with redirect_stdout(io.StringIO()):
            stage(source, Path(tmp))
        os.environ["SCRAP_SCHEMA_DIR"] = tmp
        files["witnesses.txt"] = witnesses(methods)
        files.update(samples())
    verify_pins(files, (DATA / "outputs.sha256").read_text())
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    dest = parser.parse_args().output.resolve()
    if dest == ROOT or ROOT in dest.parents:
        parser.error("choose a fresh output directory outside the checkout")
    files = build()
    files["capture.md"] = (HERE / "capture.md").read_bytes()
    dest.mkdir()
    for name, data in files.items():
        (dest / name).write_bytes(data)
    (dest / "SHA256SUMS").write_text(
        "".join(f"{digest(data)}  {name}\n" for name, data in sorted(files.items()))
    )
    print("325 Annex items checked locally. Independent interoperability UNVERIFIED.")


if __name__ == "__main__":
    main()
