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


BANNED_CHAINS = (
    "time.time", "time.time_ns", "time.localtime", "time.gmtime",
    "time.ctime", "time.asctime",
    "datetime.datetime.now", "datetime.datetime.utcnow",
    "datetime.datetime.today", "datetime.date.today",
    "datetime.now", "datetime.utcnow", "datetime.today",
    "date.today", "os.urandom", "uuid.uuid4", "uuid.uuid1",
)


def is_banned_clock_or_random(chain):
    if chain in BANNED_CHAINS:
        return True
    if chain.startswith(("random.", "secrets.")):
        return True
    return chain in ("random", "secrets")


def _chain_of(node):
    parts, cursor = [], node
    while isinstance(cursor, ast.Attribute):
        parts.append(cursor.attr)
        cursor = cursor.value
    if isinstance(cursor, ast.Name):
        parts.append(cursor.id)
        return ".".join(reversed(parts))
    return None


def resolved_chains(text):
    """Attribute/name chains with import and assignment aliases
    resolved to canonical dotted paths, so renamed clock or
    randomness APIs are still recognised. time.monotonic and
    friends resolve to allowed chains."""
    tree = ast.parse(text)
    aliases = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname or alias.name.split(".")[0]
                aliases[bound] = alias.name if alias.asname else bound
        elif isinstance(node, ast.ImportFrom) and not node.level:
            for alias in node.names:
                bound = alias.asname or alias.name
                aliases[bound] = "%s.%s" % (node.module, alias.name)

    def resolve(chain):
        if chain is None:
            return None
        root, _, rest = chain.partition(".")
        if root in aliases:
            base = aliases[root]
            return base + ("." + rest if rest else "")
        return chain

    for _ in range(8):
        changed = False
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                target = node.targets[0]
                if isinstance(target, ast.Name):
                    value_chain = _chain_of(node.value)
                    if value_chain is not None:
                        resolved = resolve(value_chain)
                        if aliases.get(target.id) != resolved:
                            aliases[target.id] = resolved
                            changed = True
        if not changed:
            break

    chains = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            resolved = resolve(_chain_of(node))
            if resolved:
                chains.add(resolved)
        elif isinstance(node, ast.Name):
            resolved = resolve(node.id)
            if resolved:
                chains.add(resolved)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                chains.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and not node.level:
            for alias in node.names:
                chains.add("%s.%s" % (node.module, alias.name))
        elif (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "getattr"
                and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant)
                and isinstance(node.args[1].value, str)):
            base = resolve(_chain_of(node.args[0]))
            if base:
                chains.add(base + "." + node.args[1].value)
    return chains


def float_violations(text):
    """float used as a value, call or alias is banned; float named
    only inside an isinstance guard or a type identity comparison
    is the honest rejection guard the contract requires."""
    tree = ast.parse(text)
    allowed = set()

    def allow_type_arg(node):
        if isinstance(node, ast.Name) and node.id == "float":
            allowed.add(id(node))
        elif isinstance(node, (ast.Tuple, ast.List)):
            for element in node.elts:
                allow_type_arg(element)

    for node in ast.walk(tree):
        if (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "isinstance"
                and len(node.args) >= 2):
            allow_type_arg(node.args[1])
        elif isinstance(node, ast.Compare):
            operands = [node.left] + list(node.comparators)
            has_type_call = any(
                isinstance(item, ast.Call)
                and isinstance(item.func, ast.Name)
                and item.func.id == "type"
                for item in operands)
            if has_type_call and all(
                    isinstance(op, (ast.Is, ast.IsNot, ast.Eq,
                                    ast.NotEq))
                    for op in node.ops):
                for item in operands:
                    if isinstance(item, ast.Name) and item.id == "float":
                        allowed.add(id(item))

    violations = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Name) and node.id == "float"
                and id(node) not in allowed):
            violations.append("float reference line %d" % node.lineno)
        elif isinstance(node, ast.Attribute) and node.attr == "float":
            violations.append("float attribute line %d" % node.lineno)
        elif (isinstance(node, ast.Constant)
                and isinstance(node.value, float)):
            violations.append("float literal line %d" % node.lineno)
    return violations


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
            for chain in resolved_chains(text):
                self.assertFalse(
                    is_banned_clock_or_random(chain),
                    "%s uses %s" % (name, chain))

    def test_no_float_money_path(self):
        for name, text in sources().items():
            violations = float_violations(text)
            self.assertEqual(violations, [], name)

    def test_imports_within_whitelist(self):
        allowed = (sys.stdlib_module_names - BANNED_MODULES) | {
            "pg8000", "redis", "app"}
        for name, text in sources().items():
            for root in imported_roots(text):
                self.assertIn(root, allowed,
                              "%s imports %s" % (name, root))


if __name__ == "__main__":
    unittest.main()
