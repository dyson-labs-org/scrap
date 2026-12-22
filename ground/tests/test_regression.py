"""Controls for the offline runner and its rejection evidence."""

import io
import json
import os
import unittest
from contextlib import redirect_stdout
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from lxml import etree

from ground.regression import HERE, Failure, check, read_pin, stage
from ground.regression.__main__ import require_coverage
from ground.regression.cases import other_schema
from ground.scrap_ground.model import Code, GroundError
from ground.scrap_ground.xml import CSSM_DIR, MAX_BYTES, _parse


class RegressionTests(unittest.TestCase):
    def test_missing_ground_vectors_fail_discovery(self):
        required = set((HERE / "required-tests.txt").read_text().splitlines())
        vectors = "test_time.TimeTests.test_ground_vectors"
        self.assertIn(vectors, required)
        # An unrelated addition must not mask disappearing tests, even when
        # it restores the same total. A whole empty module must fail too.
        extra = {"test_new.NewTests.test_addition"}
        with redirect_stdout(io.StringIO()):
            require_coverage(required | extra)
        for removed in ({vectors}, {i for i in required if i.startswith("test_time.")}):
            with self.subTest(removed=sorted(removed)):
                output = io.StringIO()
                with redirect_stdout(output), self.assertRaises(Failure):
                    require_coverage((required - removed) | extra)
                row = json.loads(output.getvalue())
                self.assertEqual(row["stage"], "discovery")
                self.assertEqual(row["observed"], {"missing": sorted(removed)})

    def test_negatives_require_exact_failure(self):
        for error in (
            None,
            GroundError(Code.HOLD, "ambiguous origin"),
            ValueError("missing origin"),
        ):
            with self.subTest(error=error):
                output = io.StringIO()
                with (
                    redirect_stdout(output),
                    self.assertRaises(Failure),
                    check("pair", "correlation", "hold: missing origin"),
                ):
                    if error:
                        raise error
                row = json.loads(output.getvalue())
                self.assertEqual(row["outcome"], "unexpected failure")
                self.assertEqual(row["fixture"], "pair")
                self.assertEqual(row["stage"], "correlation")
                self.assertNotEqual(row["expected"], row["observed"])

    def test_pins_fail_before_parsing(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            digest = sha256(b"example").hexdigest()
            name = "example.xml"
            path = root / name
            with self.assertRaises(FileNotFoundError):
                read_pin(root, name, digest)
            for payload in (b"changed", b"x" * (MAX_BYTES + 1)):
                path.write_bytes(payload)
                with self.assertRaises(ValueError):
                    read_pin(root, name, digest)
            path.write_bytes(b"example")
            self.assertEqual(read_pin(root, name, digest), b"example")
            (root / "alias.xml").symlink_to(path)
            with self.assertRaises(ValueError):
                read_pin(root, "alias.xml", digest)

    def test_missing_input_report_is_stable(self):
        reports = []
        for _ in range(2):
            with TemporaryDirectory() as tmp:
                output = io.StringIO()
                with redirect_stdout(output), self.assertRaises(Failure):
                    stage(Path(tmp), Path(tmp) / "unused")
                self.assertNotIn(tmp, output.getvalue())
                reports.append(json.loads(output.getvalue()))
        self.assertEqual(reports[0], reports[1])
        self.assertEqual(reports[0]["stage"], "sha256")
        self.assertIn("FileNotFoundError", reports[0]["observed"])

    def test_other_traj_strict_wildcard(self):
        with TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            root = Path(tmp)
            stage(Path(os.environ["SCRAP_SCHEMA_DIR"]).resolve(), root)
            schema = other_schema(root)
            data = (
                root / CSSM_DIR / "Example-902x09b01-SMURFSubmitTrajDataOther.xml"
            ).read_bytes()
            instance = _parse(data)
            schema.assertValid(instance)
            node = instance.find(".//{urn:OtherTraj}trajData")
            node.getparent().remove(node)
            with self.assertRaises(etree.DocumentInvalid):
                schema.assertValid(instance)
