"""Run from the checkout root after separate release preparation."""

import argparse
import os
import sys
import unittest
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from . import ROOT, Failure, check, report, stage


def adapters():
    tests = ROOT / "ground/tests"
    for name in ("xml", "time", "mps", "smurf", "spdf", "regression"):
        path = tests / f"test_{name}.py"
        if not path.is_file():
            report(path.name, "discovery", "required test module", "missing")
    suite = unittest.TestLoader().discover(str(tests))
    discovered = suite.countTestCases()
    result = unittest.TestResult()
    suite.run(result)
    for test, detail in (
        result.errors + result.failures + result.skipped + result.expectedFailures
    ):
        detail = detail.replace(str(ROOT), "<checkout>").replace(
            os.environ["SCRAP_SCHEMA_DIR"], "<pins>"
        )
        report(test.id(), "ground tests", "pass", detail.strip())
    for test in result.unexpectedSuccesses:
        report(test.id(), "ground tests", "pass", "unexpected success")
    if not result.testsRun:
        report("ground/tests", "discovery", "nonempty suite", "no tests")
    report("ground/tests", "discovered tests passed", discovered, result.testsRun)


def offline(event, args):
    if event.startswith("socket."):
        raise RuntimeError(f"network disabled: {event}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="verify pinned inputs and exit before discovery",
    )
    args = parser.parse_args()
    sys.addaudithook(offline)
    with check("ground/requirements.txt", "dependencies"):
        expected = (ROOT / "ground/requirements.txt").read_text().strip()
        report("lxml", "dependencies", expected, "lxml==" + version("lxml"))
        from lxml import etree  # noqa: F401
    with check("SCRAP_SCHEMA_DIR", "preparation"):
        if not os.environ.get("SCRAP_SCHEMA_DIR"):
            raise ValueError("set SCRAP_SCHEMA_DIR to the prepared release directory")
        source = Path(os.environ["SCRAP_SCHEMA_DIR"]).resolve(strict=True)
        if not source.is_dir():
            raise ValueError("expected prepared directory")
    with TemporaryDirectory() as directory:
        target = Path(directory)
        names = stage(source, target)
        if args.verify_only:
            return
        # Fixture modules load published bytes on import. Import only after staging.
        os.environ["SCRAP_SCHEMA_DIR"] = directory
        with check("ground.regression", "suite"):
            from .cases import run

            run(target, names)
            adapters()


if __name__ == "__main__":
    try:
        main()
    except Failure:
        sys.exit(1)
