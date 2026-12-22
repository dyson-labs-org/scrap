"""Negative controls for the v1 evidence record."""

import csv
import unittest
from unittest.mock import patch

from . import DATA, HERE, assessment, validate, verify_pins
from .__main__ import witnesses


def read(family):
    return list(csv.DictReader((DATA / f"{family}.csv").read_text().splitlines()))


class RecordTests(unittest.TestCase):
    def test_record(self):
        self.assertTrue(assessment())

    def test_missing_duplicate_and_substitution(self):
        for family in ("smurf", "spdf", "mps"):
            rows = read(family)
            for changed in (
                rows[:-1],
                rows + [rows[0]],
                rows[:7] + rows[8:] + [rows[-1]],
            ):
                with self.assertRaisesRegex(ValueError, "Annex row"):
                    validate(family, changed)

    def test_no_promotion(self):
        for family, items in (
            ("mps", ("F.1", "F.2", "F.3", "S.1", "I.1")),
            ("smurf", ("15", "16", "53")),
            ("spdf", ("14", "9.1")),
        ):
            for item in items:
                rows = read(family)
                next(row for row in rows if row["item"] == item)["support"] = "Y"
                with self.assertRaisesRegex(ValueError, "claim"):
                    validate(family, rows)

    def test_bad_evidence(self):
        rows = read("smurf")
        rows[0]["evidence"] = "../../external.md"
        with self.assertRaisesRegex(ValueError, "evidence"):
            validate("smurf", rows)
        with self.assertRaisesRegex(ValueError, "unknown evidence"):
            witnesses({"test_spdf.test_missing"})

    def test_stale_bytes(self):
        with self.assertRaisesRegex(ValueError, "stale"):
            verify_pins({"request.xml": b"changed"}, "0" * 64 + "  request.xml")

    def test_unreviewed_statement(self):
        original = type(HERE).read_bytes

        def changed(path):
            data = original(path)
            return (
                data.replace(b"UNVERIFIED", b"VERIFIED")
                if path == HERE / "README.md"
                else data
            )

        with (
            patch.object(type(HERE), "read_bytes", changed),
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            assessment()
