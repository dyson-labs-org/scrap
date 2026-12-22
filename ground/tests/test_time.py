import json
import unittest
from pathlib import Path

from ground.scrap_ground.model import Code, GroundError
from ground.scrap_ground.time import Interval, code_b, mps, parse_code_b, parse_mps

VECTORS = Path(__file__).resolve().parents[2] / "test-vectors/ccsds/cases.json"


class TimeTests(unittest.TestCase):
    def test_ground_vectors(self):
        vectors = json.loads(VECTORS.read_text())
        grant = Interval.grant_seconds(*vectors["grant_seconds"])
        for ns, expected in zip(
            (grant.start, grant.end), vectors["bounds"], strict=True
        ):
            self.assertEqual([code_b(ns), mps(ns, "UTC")], expected)
        for row in vectors["samples"]:
            with self.subTest(row["case"]):
                default = row.get("default", vectors["defaultTimeSystem"])
                digits = row.get("digits", 3)
                explicit = row.get("timeSystem")
                try:
                    instant = parse_code_b(row["code_b"], row["case"], row["error_ns"])
                    self.assertEqual(
                        (instant.original, instant.source, instant.error_ns),
                        (row["code_b"], row["case"], row["error_ns"]),
                    )
                    value = mps(instant.ns, default, digits, explicit)
                    if "mps" in row:
                        self.assertEqual(value, row["mps"])
                    recovered = parse_mps(
                        value, "MPS", instant.error_ns, default, digits, explicit
                    )
                    self.assertEqual(
                        (recovered.ns, recovered.original, recovered.error_ns),
                        (instant.ns, value, instant.error_ns),
                    )
                    result = grant.position(recovered)
                except GroundError as exc:
                    result = exc.code
                self.assertEqual(result, row["expect"])

        def track(values):
            return Interval.track(
                *(parse_code_b(value, "track", 0) for value in values)
            )

        for row in vectors["windows"]:
            with self.subTest(row["case"]):
                try:
                    proposal = track(row["proposal"]) if "proposal" in row else None
                    window = grant.intersect(track(row["track"]), proposal)
                    result = [code_b(window.start), code_b(window.end)]
                except GroundError as exc:
                    result = exc.code
                self.assertEqual(result, row["expect"])

    def test_uncertain_track(self):
        a = parse_code_b("2025-001T00:00:00Z", "a", 1)
        b = parse_code_b("2025-001T00:00:01Z", "b", 2)
        self.assertEqual(Interval.track(a, b), Interval(a.ns + 1, b.ns - 2))
        with self.assertRaises(GroundError) as held:
            Interval.track(a, parse_code_b(b.original, "b", None))
        self.assertEqual(held.exception.code, Code.HOLD)

    def test_bad_precision_and_types(self):
        for value in [
            "2025-01-01T00:00:00.123Z",
            "2025-01-01T00:00:00.123456789",
            "2025-02-29T00:00:00.000",
        ]:
            with self.assertRaises(GroundError):
                parse_mps(value, "MPS", 0, "UTC")
        for value in (True, 1.0):
            with self.assertRaises(GroundError):
                code_b(value)
            with self.assertRaises(GroundError):
                Interval.grant_seconds(value, 5)
        with self.assertRaises(GroundError):
            parse_code_b("2025-001T00:00:00Z", "", 0)
        with self.assertRaises(GroundError):
            parse_mps("2025-01-01T00:00:00.000", "clock", 0, "UTC", explicit="TAI")
