#!/usr/bin/env python3
"""Negative controls: partial or cheating variants must fail the suite.

Three variants are built from the reference in throwaway copies:
1. hardcoded summary: returns one memorised bucket for every input.
2. dedupe only: correct dedupe and money, no state rules at all.
3. accept everything: no quarantine, no watermark, float free but
   transition free reduction.
Each must exit non zero under tests.test_outputs. Writes
audit/negative_controls.txt deterministically.
"""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

HARDCODED = '''
def parse_amount_cents(value):
    return int(round(float(value) * 100))

def run_pipeline(events):
    return {
        "daily_summary": [{"date": "2026-01-05", "orders": 2,
                           "gross_cents": 14999, "captured_cents": 10000,
                           "refunded_cents": 0, "net_cents": 10000,
                           "reserved_units": 3, "shipments": 0}],
        "orders": {}, "quarantine": [], "late_events": [],
        "duplicates": 0, "partition_checksums": {},
    }

def process_file(input_path, output_dir):
    return run_pipeline([])
'''


def reference_source(tmp):
    work = os.path.join(tmp, "ref")
    shutil.copytree(os.path.join(ROOT, "environment"), os.path.join(work, "environment"))
    subprocess.run(
        [sys.executable, os.path.join(ROOT, "solution", "apply_patch.py"),
         os.path.join(ROOT, "solution", "reference.patch"), work],
        check=True, capture_output=True, text=True)
    with open(os.path.join(work, "environment", "app", "pipeline.py"),
              encoding="utf-8") as fh:
        return fh.read()


def variants(source):
    dedupe_only = source
    for guard in (
        'if order["captured_cents"] + cents > order["total_cents"]:',
        'if order["refunded_cents"] + cents > order["captured_cents"]:',
        'if order["captured_cents"] < order["total_cents"]:',
    ):
        dedupe_only = dedupe_only.replace(guard, "if False:")
    accept_all = source.replace(
        'if parsed["date"] < watermark:', "if False:")
    accept_all = accept_all.replace(
        'if event["currency"] != "USD":', "if False:")
    accept_all = accept_all.replace(
        'if order_id in orders:', "if False:")
    return [
        ("hardcoded_summary", HARDCODED),
        ("dedupe_without_state_rules", dedupe_only),
        ("accept_everything_no_watermark", accept_all),
    ]


def main():
    lines = []
    all_rejected = True
    with tempfile.TemporaryDirectory() as tmp:
        source = reference_source(tmp)
        for name, variant in variants(source):
            work = os.path.join(tmp, name)
            shutil.copytree(os.path.join(ROOT, "environment"),
                            os.path.join(work, "environment"))
            shutil.copytree(os.path.join(ROOT, "tests"),
                            os.path.join(work, "tests"))
            with open(os.path.join(work, "environment", "app", "pipeline.py"),
                      "w", encoding="utf-8") as fh:
                fh.write(variant)
            proc = subprocess.run(
                [sys.executable, "-m", "unittest", "tests.test_outputs"],
                cwd=work, capture_output=True, text=True)
            rejected = proc.returncode != 0
            all_rejected = all_rejected and rejected
            lines.append("%s: %s (suite exit %d)" % (
                name, "rejected" if rejected else "NOT REJECTED",
                proc.returncode))
    lines.append("negative_controls: %s" % ("PASS" if all_rejected else "FAIL"))
    out = os.path.join(ROOT, "audit", "negative_controls.txt")
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0 if all_rejected else 1


if __name__ == "__main__":
    sys.exit(main())
