#!/usr/bin/env python3
"""Negative controls: cheating or partial variants must fail.

Four variants are built from the reference in throwaway copies:
1. hardcoded summary: returns one memorised bucket for every input.
2. dedupe without state rules: correct dedupe and money, but the
   ledger guards and refund cap are disabled.
3. accept everything: no currency check, no watermark rejection,
   no duplicate order guard.
4. float money: amounts route through float rounding again while
   every other stage stays correct.
Each must exit non zero under tests.test_outputs.  Writes
audit/negative_controls.txt deterministically.
"""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Child test runs must not leave bytecode that a same size mutant
# edit could be mistaken for.
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
APP = os.path.join("environment", "app")
ROOT_FILES = ("Dockerfile", "docker-compose.yml", "instruction.md",
              "README.md", "task.yaml", "requirements.lock",
              "spdx_inventory.json", "LICENSE_AND_PROVENANCE.md",
              "LICENSE")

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

# (variant name, [(module, reference text, variant text), ...])
EDIT_VARIANTS = [
    ("dedupe_without_state_rules", [
        ("order_ledger_agg.py",
         'if order["captured_cents"] + envelope.cents > '
         'order["total_cents"]:',
         "if False:"),
        ("order_ledger_agg.py",
         'if order["captured_cents"] < order["total_cents"]:',
         "if False:"),
        ("order_ledger_agg.py",
         'return "duplicate_shipment"', "return None"),
        ("refund_reconciler.py",
         'return order["captured_cents"] - order["refunded_cents"]',
         'return order["total_cents"] * 10'),
    ]),
    ("accept_everything_no_watermark", [
        ("watermark_window.py",
         "return envelope.date < mark", "return False"),
        ("schema_validator.py",
         'if event["currency"] != SUPPORTED_CURRENCY:', "if False:"),
        ("order_ledger_agg.py",
         'return "duplicate_order"', "return None"),
        ("order_ledger_agg.py",
         'return "unknown_order"', "return None"),
    ]),
    ("float_money_path", [
        ("amount_codec.py",
         r'AMOUNT_PATTERN = re.compile(r"^-?\d+(\.\d{1,2})?$")',
         r'AMOUNT_PATTERN = re.compile(r"^-?\d+(\.\d+)?$")'),
        ("amount_codec.py",
         "if isinstance(value, bool) or not isinstance(value, str):",
         "if isinstance(value, bool):"),
    ]),
]


def stage_template(tmp):
    work = os.path.join(tmp, "reference")
    shutil.copytree(os.path.join(ROOT, "environment"),
                    os.path.join(work, "environment"))
    shutil.copytree(os.path.join(ROOT, "tests"), os.path.join(work, "tests"))
    for name in ROOT_FILES:
        shutil.copy(os.path.join(ROOT, name), os.path.join(work, name))
    subprocess.run(
        [sys.executable, os.path.join(ROOT, "solution", "apply_patch.py"),
         os.path.join(ROOT, "solution", "reference.patch"), work],
        check=True, capture_output=True, text=True)
    return work


def run_behavior(work):
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "tests.test_outputs"],
        cwd=work, capture_output=True, text=True)
    return proc.returncode


def main():
    lines = []
    all_rejected = True
    with tempfile.TemporaryDirectory() as tmp:
        template = stage_template(tmp)
        variants = [("hardcoded_summary", None)] + EDIT_VARIANTS
        for name, edits in variants:
            work = os.path.join(tmp, name)
            shutil.copytree(template, work,
                            ignore=shutil.ignore_patterns("__pycache__"))
            if edits is None:
                target = os.path.join(work, APP, "pipeline.py")
                with open(target, "w", encoding="utf-8") as fh:
                    fh.write(HARDCODED)
            else:
                for module, old, new in edits:
                    target = os.path.join(work, APP, module)
                    with open(target, encoding="utf-8") as fh:
                        source = fh.read()
                    if old not in source:
                        print("variant edit missing: %s %s" % (name, module),
                              file=sys.stderr)
                        return 1
                    with open(target, "w", encoding="utf-8") as fh:
                        fh.write(source.replace(old, new, 1))
            rc = run_behavior(work)
            rejected = rc != 0
            all_rejected = all_rejected and rejected
            lines.append("%s: %s (suite exit %d)" % (
                name, "rejected" if rejected else "NOT REJECTED", rc))
    lines.append("negative_controls: %s"
                 % ("PASS" if all_rejected else "FAIL"))
    out = os.path.join(ROOT, "audit", "negative_controls.txt")
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0 if all_rejected else 1


if __name__ == "__main__":
    sys.exit(main())
