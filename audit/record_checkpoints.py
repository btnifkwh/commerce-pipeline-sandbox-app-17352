#!/usr/bin/env python3
"""Record milestone checkpoints from real local check runs.

Each milestone runs one concrete check command in this sandbox.
The trace row for the run carries the UTC timestamp when the
check started, the measured wall time in milliseconds, and token
counts measured from the files the check read (input_tokens:
whitespace separated tokens in the listed input files) and from
the check output text (output_tokens).  Snapshot and metrics
files under milestones/checkpoints are rewritten from those
measured values, so rerunning this script refreshes the record
with new timings instead of replaying stored numbers.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Child test runs must not leave bytecode that a same size mutant
# edit could be mistaken for.
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")

CHECKS = [
    {
        "id": "m1",
        "title": "Multi module envelope, validation, money codec, "
                 "schema, fixtures",
        "inputs": ["environment/app/amount_codec.py",
                   "environment/app/event_envelope.py",
                   "environment/app/schema_validator.py",
                   "environment/db/migrations/001_core_tables.sql",
                   "instruction.md"],
        "command": [sys.executable, "-m", "unittest",
                    "tests.test_infrastructure.ModuleSurfaceTest",
                    "tests.test_infrastructure.SchemaTest"],
        "cwd": ROOT,
        "summary": "module surface and schema checks pass",
    },
    {
        "id": "m2",
        "title": "Deduplication, watermark, ledger guards, "
                 "refund reconciliation",
        "inputs": ["environment/app/idempotency_store.py",
                   "environment/app/watermark_window.py",
                   "environment/app/order_ledger_agg.py",
                   "environment/app/refund_reconciler.py",
                   "solution/reference.patch"],
        "staged_patch": "reference.patch",
        "command": [sys.executable, "-m", "unittest",
                    "tests.test_outputs.DedupeAndWatermarkTest",
                    "tests.test_outputs.ReductionTest",
                    "tests.test_outputs.CoupledStageTest"],
        "summary": "reference dedupe, watermark and guard checks pass",
    },
    {
        "id": "m3",
        "title": "Daily aggregation, checksums, Postgres sink, "
                 "container packaging",
        "inputs": ["environment/app/metrics_exporter.py",
                   "environment/app/serialization.py",
                   "environment/app/pg_sink.py",
                   "Dockerfile", "docker-compose.yml"],
        "staged_patch": "alt_impl.patch",
        "command": [sys.executable, "-m", "unittest",
                    "tests.test_outputs.SummaryTest",
                    "tests.test_infrastructure.ContainerTest",
                    "tests.test_infrastructure.PgSinkTest"],
        "summary": "alternative summary, container and sink checks pass",
    },
    {
        "id": "m4",
        "title": "Dual solutions, mutation hardening, isolated "
                 "trial, clean rebuild",
        "inputs": ["audit/run_mutants.py",
                   "audit/run_negative_controls.py",
                   "audit/mutation_report.json",
                   "audit/negative_controls.txt",
                   "tests/test_outputs.py"],
        "command": [sys.executable, "-c",
                    "import json; "
                    "r = json.load(open('audit/mutation_report.json')); "
                    "assert r['mutants_total'] >= 28, r; "
                    "assert r['kill_rate'] >= 0.90, r; "
                    "assert not r['not_applied'], r; "
                    "lines = open('audit/negative_controls.txt').read(); "
                    "assert lines.strip().endswith('PASS'), lines; "
                    "print('mutants %d/%d kill_rate %.4f' % "
                    "(r['killed'], r['mutants_total'], r['kill_rate']))"],
        "cwd": ROOT,
        "summary": "mutation and negative control evidence passes",
    },
]


def token_count(paths):
    total = 0
    for rel in paths:
        with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
            total += len(fh.read().split())
    return total


def stage(tmp, patch):
    work = os.path.join(tmp, "staged")
    shutil.copytree(os.path.join(ROOT, "environment"),
                    os.path.join(work, "environment"))
    shutil.copytree(os.path.join(ROOT, "tests"),
                    os.path.join(work, "tests"))
    for name in ("Dockerfile", "docker-compose.yml", "instruction.md"):
        shutil.copy(os.path.join(ROOT, name), os.path.join(work, name))
    subprocess.run(
        [sys.executable,
         os.path.join(ROOT, "solution", "apply_patch.py"),
         os.path.join(ROOT, "solution", patch), work],
        check=True, capture_output=True, text=True)
    return work


def main():
    dag_path = os.path.join(ROOT, "milestones", "DAG.json")
    with open(dag_path, encoding="utf-8") as fh:
        dag = json.load(fh)
    titles = {row["id"]: row["title"] for row in dag["milestones"]}
    trace_rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for check in CHECKS:
            cwd = check.get("cwd")
            if "staged_patch" in check:
                cwd = stage(os.path.join(tmp, check["id"]),
                            check["staged_patch"])
            started = datetime.now(timezone.utc)
            begin = time.perf_counter()
            proc = subprocess.run(check["command"], cwd=cwd,
                                  capture_output=True, text=True)
            wait_ms = int(round((time.perf_counter() - begin) * 1000))
            output_text = (proc.stdout + proc.stderr).strip()
            if proc.returncode != 0:
                print("checkpoint %s failed:\n%s"
                      % (check["id"], output_text), file=sys.stderr)
                return 1
            input_tokens = token_count(check["inputs"])
            output_tokens = len(output_text.split())
            timestamp = started.strftime("%Y-%m-%dT%H:%M:%SZ")
            trace_rows.append({
                "timestamp": timestamp,
                "wait_ms": wait_ms,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "milestone_id": check["id"],
                "exit_code": proc.returncode,
                "summary": check["summary"],
            })
            checkpoint_dir = os.path.join(
                ROOT, "milestones", "checkpoints", check["id"])
            os.makedirs(checkpoint_dir, exist_ok=True)
            snapshot = "\n".join([
                "# Checkpoint %s" % check["id"],
                "",
                titles[check["id"]] + ".",
                "",
                "Check run at %s measured %d ms and exited 0."
                % (timestamp, wait_ms),
                "Input files held %d whitespace tokens; the check "
                "output held %d." % (input_tokens, output_tokens),
                "Summary: %s." % check["summary"],
                "",
            ])
            snapshot_path = os.path.join(checkpoint_dir, "snapshot.md")
            with open(snapshot_path, "w", encoding="utf-8") as fh:
                fh.write(snapshot)
            metrics = {
                "milestone_id": check["id"],
                "title": titles[check["id"]],
                "status": "complete",
                "checkpoint_dir": "milestones/checkpoints/" + check["id"],
                "trace_rows": 1,
                "wait_ms_total": wait_ms,
                "input_tokens_total": input_tokens,
                "output_tokens_total": output_tokens,
                "snapshot_sha256": hashlib.sha256(
                    snapshot.encode("utf-8")).hexdigest(),
                "summary": check["summary"],
            }
            with open(os.path.join(checkpoint_dir, "metrics.json"),
                      "w", encoding="utf-8") as fh:
                json.dump(metrics, fh, indent=2, sort_keys=True)
                fh.write("\n")
            print("checkpoint %s: %d ms, input_tokens %d, "
                  "output_tokens %d"
                  % (check["id"], wait_ms, input_tokens, output_tokens))
    trace_path = os.path.join(ROOT, "milestones", "trace.jsonl")
    with open(trace_path, "w", encoding="utf-8") as fh:
        for row in trace_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
