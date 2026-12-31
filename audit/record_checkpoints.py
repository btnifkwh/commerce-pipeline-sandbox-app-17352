#!/usr/bin/env python3
"""Record milestone checkpoints from real local check runs.

Each milestone runs one concrete check command in this sandbox
through audit/checkpoint_check.py.  The metrics row for the run
carries the UTC timestamp when the check started, the measured
wall time in milliseconds, the SHA-256 and byte size of every
listed input file, and the real API billing fields copied from
milestones/trace.jsonl for the same milestone.  No proxy token
counts are recorded.  Snapshot and metrics files under
checkpoints/ are rewritten from those measured values, so
rerunning this script refreshes the record with new timings
instead of replaying stored numbers.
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
                   "environment/db/init/01_schema.sql",
                   "instruction.md"],
        "command": [sys.executable, "-B",
                    "audit/checkpoint_check.py", "m1"],
        "cwd": ROOT,
        "summary": "module surface, schema, container and license checks pass",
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
        "command": [sys.executable, "-B",
                    "audit/checkpoint_check.py", "m2"],
        "cwd": ROOT,
        "summary": "reference dedupe, watermark and guard checks pass",
    },
    {
        "id": "m3",
        "title": "Daily aggregation, checksums, Postgres sink, "
                 "Redis cache, HTTP service, container packaging",
        "inputs": ["environment/app/metrics_exporter.py",
                   "environment/app/serialization.py",
                   "environment/app/pg_sink.py",
                   "environment/app/cache_store.py",
                   "environment/app/http_service.py",
                   "Dockerfile", "docker-compose.yml"],
        "command": [sys.executable, "-B",
                    "audit/checkpoint_check.py", "m3"],
        "cwd": ROOT,
        "summary": "alternative summary, container, sink and cache checks pass",
    },
    {
        "id": "m4",
        "title": "Dual solutions, mutation hardening, live "
                 "integration, clean rebuild",
        "inputs": ["audit/run_mutants.py",
                   "audit/run_negative_controls.py",
                   "audit/mutation_report.json",
                   "audit/negative_controls.txt",
                   "tests/test_outputs.py"],
        "command": [sys.executable, "-B",
                    "audit/checkpoint_check.py", "m4"],
        "cwd": ROOT,
        "summary": "mutation and negative control evidence passes",
    },
]


def input_files(paths):
    rows = []
    for rel in paths:
        with open(os.path.join(ROOT, rel), "rb") as fh:
            data = fh.read()
        rows.append({"path": rel, "bytes": len(data),
                     "sha256": hashlib.sha256(data).hexdigest()})
    return rows


def trace_billing(milestone_id):
    path = os.path.join(ROOT, "milestones", "trace.jsonl")
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("milestone_id") == milestone_id:
                return {key: row[key] for key in (
                    "timestamp", "wait_ms", "input_tokens",
                    "output_tokens", "cached_input_tokens", "model",
                    "exit_code") if key in row}
    return {}




def main():
    dag_path = os.path.join(ROOT, "milestones", "DAG.json")
    with open(dag_path, encoding="utf-8") as fh:
        dag = json.load(fh)
    titles = {row["id"]: row["title"] for row in dag["milestones"]}
    with tempfile.TemporaryDirectory() as tmp:
        for check in CHECKS:
            cwd = check.get("cwd", ROOT)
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
            inputs = input_files(check["inputs"])
            billing = trace_billing(check["id"])
            timestamp = started.strftime("%Y-%m-%dT%H:%M:%SZ")
            checkpoint_dir = os.path.join(
                ROOT, "checkpoints", check["id"])
            os.makedirs(checkpoint_dir, exist_ok=True)
            snapshot = "\n".join([
                "# Checkpoint %s" % check["id"],
                "",
                titles[check["id"]] + ".",
                "",
                "Check run at %s measured %d ms and exited 0."
                % (timestamp, wait_ms),
                "Input files: %d files, %d bytes total, each "
                "recorded with its SHA-256 in metrics.json."
                % (len(inputs),
                   sum(row["bytes"] for row in inputs)),
                "Real API billing from milestones/trace.jsonl: "
                "input_tokens %s, output_tokens %s, model %s."
                % (billing.get("input_tokens"),
                   billing.get("output_tokens"),
                   billing.get("model")),
                "Summary: %s." % check["summary"],
                "",
            ])
            snapshot_path = os.path.join(checkpoint_dir, "snapshot.md")
            with open(snapshot_path, "w", encoding="utf-8") as fh:
                fh.write(snapshot)
            metrics = {
                "milestone_id": check["id"],
                "title": titles[check["id"]],
                "checkpoint": "checkpoints/" + check["id"],
                "recorded_at": timestamp,
                "wait_ms_total": wait_ms,
                "check_exit_code": proc.returncode,
                "input_files": inputs,
                "trace_billing": billing,
                "snapshot_sha256": hashlib.sha256(
                    snapshot.encode("utf-8")).hexdigest(),
                "summary": check["summary"],
            }
            with open(os.path.join(checkpoint_dir, "metrics.json"),
                      "w", encoding="utf-8") as fh:
                json.dump(metrics, fh, indent=2, sort_keys=True)
                fh.write("\n")
            print("checkpoint %s: %d ms, %d input files, "
                  "trace input_tokens %s"
                  % (check["id"], wait_ms, len(inputs),
                     billing.get("input_tokens")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
