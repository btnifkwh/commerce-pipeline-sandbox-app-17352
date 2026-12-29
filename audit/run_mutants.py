#!/usr/bin/env python3
"""Semantic mutation testing against the behavior suite.

Each mutant is one targeted edit of the reference implementation,
applied in a throwaway copy of environment/ plus tests/. A mutant is
killed when the behavior suite fails on it. Writes
audit/mutation_report.json with no timings, so the report is byte
stable across runs.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

MUTANTS = [
    ("cents_factor_10", "int(whole) * 100", "int(whole) * 10"),
    ("frac_not_padded", 'frac = (frac + "0")[:2]', 'frac = frac[:2]'),
    ("sign_dropped", 'sign = -1 if text.startswith("-") else 1', "sign = 1"),
    ("float_amounts_accepted", "if isinstance(value, bool) or not isinstance(value, str):",
     "if isinstance(value, bool):"),
    ("three_decimal_places", r'AMOUNT_RE = re.compile(r"^-?\d+(\.\d{1,2})?$")',
     r'AMOUNT_RE = re.compile(r"^-?\d+(\.\d{1,3})?$")'),
    ("dedupe_disabled", "if event_id in seen_ids:", "if False and event_id in seen_ids:"),
    ("duplicate_not_counted", "duplicates += 1", "duplicates += 0"),
    ("watermark_zero_days", "WATERMARK_DAYS = 2", "WATERMARK_DAYS = 0"),
    ("watermark_five_days", "WATERMARK_DAYS = 2", "WATERMARK_DAYS = 5"),
    ("watermark_inclusive", 'if parsed["date"] < watermark:',
     'if parsed["date"] <= watermark:'),
    ("late_still_applied", "late_events.append(event_id)\n                continue",
     "late_events.append(event_id)"),
    ("currency_check_dropped", 'if event["currency"] != "USD":', "if False:"),
    ("unknown_type_accepted", 'if event["type"] not in KNOWN_TYPES:', "if False:"),
    ("zero_amount_accepted", 'if parsed["cents"] <= 0:', 'if parsed["cents"] < 0:'),
    ("quantity_zero_accepted", "or quantity <= 0:", "or quantity < 0:"),
    ("priority_payment_before_order", '"order_created": 0,', '"order_created": 9,'),
    ("priority_refund_first", '"refund_issued": 4,', '"refund_issued": -1,'),
    ("reversed_event_time", 'pair[1]["moment"],',
     '-pair[1]["moment"].timestamp(),'),
    ("overpayment_allowed", 'if order["captured_cents"] + cents > order["total_cents"]:',
     'if order["captured_cents"] + cents > order["total_cents"] * 2:'),
    ("exact_payment_rejected", 'if order["captured_cents"] + cents > order["total_cents"]:',
     'if order["captured_cents"] + cents >= order["total_cents"]:'),
    ("refund_cap_dropped", 'if order["refunded_cents"] + cents > order["captured_cents"]:',
     "if False:"),
    ("shipment_before_paid_allowed", 'if order["captured_cents"] < order["total_cents"]:',
     "if False:"),
    ("duplicate_shipment_allowed", 'if order["shipped"]:\n                reject("duplicate_shipment")',
     'if False:\n                reject("duplicate_shipment")'),
    ("unknown_order_created", 'if order is None:\n            reject("unknown_order")',
     'if order is None and kind == "never":\n            reject("unknown_order")'),
    ("duplicate_order_overwrites", 'if order_id in orders:\n                reject("duplicate_order")',
     'if False:\n                reject("duplicate_order")'),
    ("net_adds_refunds", 'bucket["net_cents"] = bucket["captured_cents"] - bucket["refunded_cents"]',
     'bucket["net_cents"] = bucket["captured_cents"] + bucket["refunded_cents"]'),
    ("gross_counts_captures", 'bucket["gross_cents"] += cents',
     'bucket["gross_cents"] += 0'),
    ("reserved_units_ignored", 'order["reserved_units"] += parsed["quantity"]',
     'order["reserved_units"] += 0'),
    ("shipped_status_lost", 'if order["shipped"]:\n        order["status"] = "shipped"',
     'if False:\n        order["status"] = "shipped"'),
    ("checksum_not_canonical", 'separators=(",", ":")', 'separators=(", ", ": ")'),
]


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


def run_suite(tmp, name, source):
    work = os.path.join(tmp, name)
    shutil.copytree(os.path.join(ROOT, "environment"), os.path.join(work, "environment"))
    shutil.copytree(os.path.join(ROOT, "tests"), os.path.join(work, "tests"))
    target = os.path.join(work, "environment", "app", "pipeline.py")
    with open(target, "w", encoding="utf-8") as fh:
        fh.write(source)
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "tests.test_outputs"],
        cwd=work, capture_output=True, text=True)
    return proc.returncode


def main():
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        source = reference_source(tmp)
        baseline_rc = run_suite(tmp, "baseline_ref", source)
        if baseline_rc != 0:
            print("reference does not pass; mutants meaningless", file=sys.stderr)
            return 1
        for name, old, new in MUTANTS:
            if old not in source:
                results.append({"mutant": name, "status": "not_applied"})
                continue
            rc = run_suite(tmp, "mut_" + name, source.replace(old, new, 1))
            results.append({"mutant": name,
                            "status": "killed" if rc != 0 else "survived"})
    killed = sum(1 for row in results if row["status"] == "killed")
    report = {
        "mutants_total": len(results),
        "killed": killed,
        "survived": [row["mutant"] for row in results if row["status"] == "survived"],
        "not_applied": [row["mutant"] for row in results
                        if row["status"] == "not_applied"],
        "kill_rate": round(killed / len(results), 4) if results else 0,
        "results": results,
    }
    out = os.path.join(ROOT, "audit", "mutation_report.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, sort_keys=True)
        fh.write("\n")
    print("mutants: %d/%d killed (%.1f%%)" % (
        killed, len(results), 100.0 * report["kill_rate"]))
    return 0 if report["kill_rate"] >= 0.85 and not report["not_applied"] else 1


if __name__ == "__main__":
    sys.exit(main())
