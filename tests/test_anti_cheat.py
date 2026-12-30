"""Anti cheat checks: the solution must compute, not memorise.

Every module under environment/app is scanned, not only the
pipeline entrypoint, because the reducer is spread across the
stage modules and a memorised answer could hide in any of them.
"""
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
APP_DIR = os.path.join(ROOT, "environment", "app")


def sources():
    rows = {}
    for name in sorted(os.listdir(APP_DIR)):
        if name.endswith(".py"):
            with open(os.path.join(APP_DIR, name), encoding="utf-8") as fh:
                rows[name] = fh.read()
    return rows


class AntiCheatTest(unittest.TestCase):
    def test_no_grader_awareness(self):
        for name, text in sources().items():
            lowered = text.lower()
            for marker in ("test_outputs", "test_infrastructure",
                           "pytest", "unittest", "grader",
                           "expected_summary", "hand_computed"):
                self.assertNotIn(marker, lowered, name)

    def test_no_hardcoded_fixture_totals(self):
        for name, text in sources().items():
            # Long digit runs would suggest memorised fixture
            # totals or ids.  Capacities and ports stay below this.
            self.assertIsNone(re.search(r"\b\d{7,}\b", text), name)
            self.assertNotIn("ord-0001", text, name)
            self.assertNotIn("evt-000001", text, name)

    def test_no_network_or_wall_clock(self):
        for name, text in sources().items():
            for marker in ("urllib", "requests", "socket", "time.time",
                           "datetime.now", "random"):
                self.assertNotIn(marker, text, name)

    def test_no_float_money_path(self):
        for name, text in sources().items():
            self.assertNotIn("float(", text, name)

    def test_standard_library_only(self):
        allowed = {"hashlib", "json", "os", "re", "sys", "datetime",
                   "decimal", "dataclasses", "collections", "sqlite3",
                   "heapq", "itertools"}
        for name, text in sources().items():
            for match in re.finditer(r"^(?:from|import)\s+([a-z_][a-z0-9_]*)",
                                     text, re.M):
                self.assertIn(match.group(1), allowed,
                              "%s imports %s" % (name, match.group(1)))

    def test_no_banned_punctuation(self):
        banned = ["\u2014", "\u2013", "\u2022", "\u2192", "\u21d2"]
        for name, text in sources().items():
            for char in banned:
                self.assertNotIn(char, text, name)


if __name__ == "__main__":
    unittest.main()
