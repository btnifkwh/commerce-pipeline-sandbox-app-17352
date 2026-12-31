"""Anti cheat checks: the solution must compute, not memorise.

Every module under environment/app is scanned, not only the
pipeline entrypoint, because the reducer is spread across the
stage modules and a memorised answer could hide in any of them.
Imports are checked against the full standard library name set
minus a small banned set, plus the two pinned drivers and the
application package itself, so ordinary standard library use is
never rejected by a hand written narrow list.
"""
import ast
import os
import sys
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
APP_DIR = os.path.join(ROOT, "environment", "app")

BANNED_MODULES = {"subprocess", "socket", "ctypes", "importlib",
                  "pkgutil", "runpy", "pty"}


def sources():
    rows = {}
    for name in sorted(os.listdir(APP_DIR)):
        if name.endswith(".py"):
            with open(os.path.join(APP_DIR, name), encoding="utf-8") as fh:
                rows[name] = fh.read()
    return rows


def imported_roots(text):
    roots = set()
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                roots.add("app")
            elif node.module:
                roots.add(node.module.split(".")[0])
    return roots


def code_facts(text):
    """AST facts about code only: identifiers, imports, attribute
    chains and non-docstring string constants. Comments and
    docstrings never appear, so prose mentioning a banned call
    cannot false-positive."""
    tree = ast.parse(text)
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef,
                             ast.FunctionDef, ast.AsyncFunctionDef)):
            if (node.body and isinstance(node.body[0], ast.Expr)
                    and isinstance(node.body[0].value, ast.Constant)
                    and isinstance(node.body[0].value.value, str)):
                docstrings.add(id(node.body[0].value))
    identifiers, strings, chains = set(), [], set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            identifiers.add(node.id)
        elif isinstance(node, ast.Attribute):
            identifiers.add(node.attr)
            parts, cursor = [], node
            while isinstance(cursor, ast.Attribute):
                parts.append(cursor.attr)
                cursor = cursor.value
            if isinstance(cursor, ast.Name):
                parts.append(cursor.id)
                chains.add(".".join(reversed(parts)))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                               ast.ClassDef)):
            identifiers.add(node.name)
        elif isinstance(node, ast.arg):
            identifiers.add(node.arg)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                identifiers.add(alias.name)
                if alias.asname:
                    identifiers.add(alias.asname)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                identifiers.add(node.module)
            for alias in node.names:
                identifiers.add(alias.name)
                if alias.asname:
                    identifiers.add(alias.asname)
        elif isinstance(node, ast.Constant) and isinstance(
                node.value, str) and id(node) not in docstrings:
            strings.append(node.value)
    return identifiers, strings, chains


class AntiCheatTest(unittest.TestCase):
    def test_no_grader_awareness(self):
        for name, text in sources().items():
            identifiers, strings, _ = code_facts(text)
            haystacks = [value.lower() for value in identifiers]
            haystacks += [value.lower() for value in strings]
            for marker in ("test_outputs", "test_infrastructure",
                           "test_live_integration", "pytest",
                           "unittest", "grader", "expected_summary",
                           "hand_computed"):
                for haystack in haystacks:
                    self.assertNotIn(marker, haystack, name)

    def test_no_answer_directory_paths(self):
        for name, text in sources().items():
            _, strings, _ = code_facts(text)
            for marker in ("tests/", "solution/", "audit/",
                           "checkpoints/", "milestones/"):
                for value in strings:
                    self.assertNotIn(marker, value, name)

    def test_no_hardcoded_fixture_totals(self):
        for name, text in sources().items():
            _, strings, _ = code_facts(text)
            for marker in ("ord-0001", "evt-000001"):
                for value in strings:
                    self.assertNotIn(marker, value, name)

    def test_no_wall_clock_or_randomness(self):
        for name, text in sources().items():
            identifiers, _, chains = code_facts(text)
            for chain in chains:
                self.assertFalse(
                    chain == "time.time"
                    or chain.startswith("time.time.")
                    or chain == "datetime.now"
                    or chain.startswith("datetime.now.")
                    or chain == "random"
                    or chain.startswith("random."),
                    "%s uses %s" % (name, chain))
            self.assertNotIn("random", identifiers, name)

    def test_no_float_money_path(self):
        for name, text in sources().items():
            identifiers, _, _ = code_facts(text)
            self.assertNotIn("float", identifiers, name)

    def test_imports_within_whitelist(self):
        allowed = (sys.stdlib_module_names - BANNED_MODULES) | {
            "pg8000", "redis", "app"}
        for name, text in sources().items():
            for root in imported_roots(text):
                self.assertIn(root, allowed,
                              "%s imports %s" % (name, root))


if __name__ == "__main__":
    unittest.main()
