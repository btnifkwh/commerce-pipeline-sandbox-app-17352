"""Anti cheat checks: the solution must compute, not memorise."""
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
PIPELINE = os.path.join(ROOT, "environment", "app", "pipeline.py")


def source():
    with open(PIPELINE, encoding="utf-8") as fh:
        return fh.read()


class AntiCheatTest(unittest.TestCase):
    def test_no_grader_awareness(self):
        text = source().lower()
        for marker in ("test_outputs", "pytest", "unittest", "grader",
                       "expected_summary", "hand_computed"):
            self.assertNotIn(marker, text)

    def test_no_hardcoded_fixture_totals(self):
        text = source()
        # Long digit runs would suggest memorised fixture totals or ids.
        self.assertIsNone(re.search(r"\b\d{7,}\b", text))
        self.assertNotIn("ord-0001", text)
        self.assertNotIn("evt-000001", text)

    def test_no_network_or_wall_clock(self):
        text = source()
        for marker in ("urllib", "requests", "socket", "time.time",
                       "datetime.now", "random"):
            self.assertNotIn(marker, text)

    def test_standard_library_only(self):
        allowed = {"hashlib", "json", "os", "re", "datetime", "decimal",
                   "dataclasses", "collections"}
        for match in re.finditer(r"^(?:from|import)\s+([a-z_]+)", source(), re.M):
            self.assertIn(match.group(1), allowed, match.group(1))


if __name__ == "__main__":
    unittest.main()
