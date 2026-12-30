#!/usr/bin/env python3
"""Full offline verification for the commerce pipeline task.

Proves, in throwaway copies so the shipped tree stays at baseline:
the untouched workspace fails, the reference and alternative
implementations pass, the fixture replays twice byte identically,
negative controls are rejected, mutants are killed, milestones replay,
the compliance scan is clean, and the checksum manifest verifies.
Every log written here is deterministic, so a second run changes
nothing and the manifest still checks out.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Child test runs must not leave bytecode that a same size mutant
# edit could be mistaken for.
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
AUDIT = os.path.join(ROOT, "audit")
FAILURES = []


def note(ok, label):
    print("%s: %s" % (label, "PASS" if ok else "FAIL"))
    if not ok:
        FAILURES.append(label)
    return ok


def write_log(name, lines):
    with open(os.path.join(AUDIT, name), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def stage(tmp, name, patch=None):
    work = os.path.join(tmp, name)
    shutil.copytree(os.path.join(ROOT, "environment"),
                    os.path.join(work, "environment"))
    shutil.copytree(os.path.join(ROOT, "tests"), os.path.join(work, "tests"))
    for name in ("Dockerfile", "docker-compose.yml", "instruction.md"):
        shutil.copy(os.path.join(ROOT, name), os.path.join(work, name))
    if patch:
        subprocess.run(
            [sys.executable, os.path.join(ROOT, "solution", "apply_patch.py"),
             os.path.join(ROOT, "solution", patch), work],
            check=True, capture_output=True, text=True)
    return work


def run_suite(work, module="tests.test_outputs"):
    if isinstance(module, (list, tuple)):
        command = [sys.executable, "-m", "unittest"] + list(module)
    else:
        command = [sys.executable, "-m", "unittest", module]
    proc = subprocess.run(command,
                          cwd=work, capture_output=True, text=True)
    ran = re.search(r"Ran (\d+) tests", proc.stderr)
    count = int(ran.group(1)) if ran else 0
    tail = [line for line in proc.stderr.splitlines() if line.strip()]
    result = tail[-1] if tail else ""
    return proc.returncode, count, result


def fixture_replay(work, tmp):
    hashes = []
    totals = None
    for label in ("replay_a", "replay_b"):
        out_dir = os.path.join(tmp, label)
        code = (
            "import json, sys; sys.path.insert(0, 'environment');"
            "from app.pipeline import process_file;"
            "r = process_file('environment/fixtures/events.jsonl', %r);"
            "print(json.dumps({"
            "'days': len(r['daily_summary']),"
            "'orders': len(r['orders']),"
            "'gross_cents': sum(d['gross_cents'] for d in r['daily_summary']),"
            "'captured_cents': sum(d['captured_cents'] for d in r['daily_summary']),"
            "'refunded_cents': sum(d['refunded_cents'] for d in r['daily_summary']),"
            "'net_cents': sum(d['net_cents'] for d in r['daily_summary']),"
            "'duplicates': r['duplicates'],"
            "'quarantine': len(r['quarantine']),"
            "'late_events': len(r['late_events'])}))" % out_dir
        )
        proc = subprocess.run([sys.executable, "-c", code], cwd=work,
                              capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr)
        totals = json.loads(proc.stdout.strip())
        digest = hashlib.sha256()
        for name in sorted(os.listdir(out_dir)):
            with open(os.path.join(out_dir, name), "rb") as fh:
                digest.update(name.encode())
                digest.update(fh.read())
        hashes.append(digest.hexdigest())
    return hashes, totals


def compliance_scan():
    allowed_imports = {"hashlib", "json", "os", "re", "sys", "datetime",
                       "decimal", "dataclasses", "collections", "shutil",
                       "subprocess", "tempfile", "random", "unittest",
                       "pathlib", "sqlite3", "heapq", "itertools", "time"}
    imports = set()
    files = 0
    secret_hits = 0
    banned_hits = 0
    banned_chars = ["\u2014", "\u2013", "\u2022", "\u2192", "\u21d2"]
    bold_label_re = re.compile(r"^\s*[-*]\s+\*\*[^*]+:\*\*", re.M)
    secret_re = re.compile(
        r"(api[_-]?key|password|secret|token)\s*[:=]\s*['\"][^'\"]+['\"]", re.I)
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in (".git", "__pycache__")]
        for name in filenames:
            rel = os.path.relpath(os.path.join(dirpath, name), ROOT)
            if rel in (os.path.join("audit", "SHA256SUMS"),
                       os.path.join("audit", "compliance_scan.txt")):
                continue
            files += 1
            if rel == os.path.join("environment", "fixtures",
                                   "events.jsonl"):
                continue
            try:
                with open(os.path.join(dirpath, name),
                          encoding="utf-8") as fh:
                    text = fh.read()
            except (UnicodeDecodeError, OSError):
                continue
            secret_hits += len(secret_re.findall(text))
            banned_hits += sum(text.count(char) for char in banned_chars)
            banned_hits += len(bold_label_re.findall(text))
            if name.endswith(".py"):
                imports.update(re.findall(
                    r"^(?:from|import)\s+([a-z_][a-z0-9_]*)", text, re.M))
    third_party = sorted(i for i in imports
                         if i not in allowed_imports and i != "app")
    with open(os.path.join(ROOT, "docker-compose.yml"),
              encoding="utf-8") as fh:
        compose = fh.read().lower()
    banned_images = [name for name in ("redis", "mysql", "mariadb",
                                       "mongo", "gpl", "agpl", "lgpl",
                                       "sspl") if name in compose]
    src_files = [name for name in os.listdir(
        os.path.join(ROOT, "environment", "app")) if name.endswith(".py")]
    src_bytes = sum(os.path.getsize(os.path.join(
        ROOT, "environment", "app", name)) for name in src_files)
    lines = [
        "files_scanned: %d" % files,
        "python_imports: %s" % ", ".join(sorted(imports)),
        "third_party_imports: %s" % (", ".join(third_party) or "none"),
        "secret_assignments_found: %d" % secret_hits,
        "banned_punctuation_found: %d" % banned_hits,
        "starting_source_files: %d" % len(src_files),
        "starting_source_bytes: %d" % src_bytes,
        "spdx_inventory: MIT (package), PSF-2.0 (Python 3.12.7 "
        "standard library), PostgreSQL (postgres:16-alpine server)",
        "copyleft_dependencies: none added by this package",
        "banned_image_or_license_terms_in_compose: %s"
        % (", ".join(banned_images) or "none"),
        "compliance_scan: %s" % (
            "PASS" if not third_party and not secret_hits
            and not banned_hits and not banned_images
            and len(src_files) >= 10 and src_bytes >= 42000 else "FAIL"),
    ]
    write_log("compliance_scan.txt", lines)
    return (not third_party and not secret_hits and not banned_hits
            and not banned_images and len(src_files) >= 10
            and src_bytes >= 42000)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        nop = stage(tmp, "nop")
        rc, count, result = run_suite(nop)
        write_log("nop_result.txt", [
            "baseline: untouched multi module environment/app package",
            "suite: tests.test_outputs, %d tests" % count,
            "exit_code: %d" % rc,
            "result: %s" % result,
            "expectation: FAIL (empty submission must not pass)",
        ])
        note(rc != 0, "nop baseline fails")

        oracle = stage(tmp, "oracle", "reference.patch")
        rc, count, result = run_suite(oracle, "tests.test_outputs")
        rc_anti, count_anti, result_anti = run_suite(
            oracle, ("tests.test_anti_cheat", "tests.test_infrastructure"))
        hashes, totals = fixture_replay(oracle, tmp)
        write_log("oracle_result.txt", [
            "reference: solution/reference.patch applied to a clean copy",
            "suite: tests.test_outputs, %d tests, exit_code %d" % (count, rc),
            "result: %s" % result,
            "anti_cheat_and_infrastructure: %d tests, exit_code %d"
            % (count_anti, rc_anti),
            "anti_cheat_result: %s" % result_anti,
            "fixture: 12000 deliveries replayed, totals %s"
            % json.dumps(totals, sort_keys=True),
        ])
        note(rc == 0 and rc_anti == 0, "reference passes all suites")

        write_log("repro_hashes.txt", [
            "fixture: environment/fixtures/events.jsonl (12000 deliveries)",
            "replay_a_sha256: %s" % hashes[0],
            "replay_b_sha256: %s" % hashes[1],
            "identical: %s" % ("yes" if hashes[0] == hashes[1] else "no"),
        ])
        note(hashes[0] == hashes[1], "fixture replay is byte identical")

        alt = stage(tmp, "alt", "alt_impl.patch")
        rc, count, result = run_suite(
            alt, ("tests.test_outputs", "tests.test_anti_cheat",
                  "tests.test_infrastructure"))
        write_log("alt_impl_result.txt", [
            "alternative: solution/alt_impl.patch applied to a clean copy",
            "strategy: Decimal money, sqlite claim table, journal "
            "replay ledger, recomputed daily buckets",
            "suite: behavior, anti cheat and infrastructure, "
            "%d tests, exit_code %d" % (count, rc),
            "result: %s" % result,
        ])
        note(rc == 0, "alternative implementation passes all suites")

    for script, label in (
        ("run_negative_controls.py", "negative controls rejected"),
        ("run_mutants.py", "mutation testing"),
        ("verify_milestones.py", "milestone replay"),
        ("run_model_trial.py", "isolated model trial recorded"),
    ):
        proc = subprocess.run([sys.executable, os.path.join(AUDIT, script)],
                              capture_output=True, text=True)
        sys.stdout.write(proc.stdout)
        if proc.returncode != 0:
            sys.stderr.write(proc.stderr)
        note(proc.returncode == 0, label)

    note(compliance_scan(), "compliance scan")

    manifest = os.path.join(AUDIT, "SHA256SUMS")
    if os.path.exists(manifest):
        proc = subprocess.run(["sha256sum", "-c", "audit/SHA256SUMS"],
                              cwd=ROOT, capture_output=True, text=True)
        ok_lines = [line for line in proc.stdout.splitlines()
                    if line.endswith(": OK")]
        print("manifest: %d files OK" % len(ok_lines))
        note(proc.returncode == 0, "sha256sum -c audit/SHA256SUMS")
    else:
        print("manifest: not present yet, run audit/make_manifest.py")

    if FAILURES:
        print("verify_all: FAIL (%s)" % ", ".join(FAILURES))
        return 1
    print("verify_all: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
