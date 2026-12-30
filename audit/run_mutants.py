#!/usr/bin/env python3
"""Semantic mutation testing against the reference implementation.

Each mutant is one targeted edit in one stage module of the
reference solution, applied in a throwaway copy of the starting
workspace plus tests.  A mutant is killed when the behavior or
infrastructure suite fails on it.  Writes
audit/mutation_report.json with no timings, so the report is byte
stable across runs.  The gate is at least 30 mutants and a kill
rate of at least 0.95 with every mutant applied.
"""
import json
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

# (name, module file, reference text, mutated text)
MUTANTS = [
    ("cents_factor_10", "amount_codec.py",
     "int(whole) * CENTS_PER_UNIT", "int(whole) * 10"),
    ("frac_not_padded", "amount_codec.py",
     'frac = (frac + "0")[:2]', "frac = frac[:2]"),
    ("sign_dropped", "amount_codec.py",
     'sign = -1 if text.startswith("-") else 1', "sign = 1"),
    ("non_string_amounts_accepted", "amount_codec.py",
     "if isinstance(value, bool) or not isinstance(value, str):",
     "if isinstance(value, bool):"),
    ("three_decimal_places", "amount_codec.py",
     r'AMOUNT_PATTERN = re.compile(r"^-?\d+(\.\d{1,2})?$")',
     r'AMOUNT_PATTERN = re.compile(r"^-?\d+(\.\d{1,3})?$")'),
    ("currency_case_insensitive", "schema_validator.py",
     'if event["currency"] != SUPPORTED_CURRENCY:',
     'if str(event["currency"]).upper() != SUPPORTED_CURRENCY:'),
    ("quantity_bool_accepted", "schema_validator.py",
     "if isinstance(quantity, bool) or \\",
     "if False or \\"),
    ("unknown_type_accepted", "schema_validator.py",
     "if kind not in KNOWN_TYPES:", "if False:"),
    ("zero_amount_accepted", "schema_validator.py",
     "if cents <= 0:", "if cents < 0:"),
    ("dedupe_key_includes_payload", "idempotency_store.py",
     "    def _key(self, event_id, fingerprint):\n        return event_id",
     "    def _key(self, event_id, fingerprint):\n"
     "        return (event_id, fingerprint)"),
    ("dedupe_disabled_in_pipeline", "pipeline.py",
     "if store.claim_raw(event):", "if False and store.claim_raw(event):"),
    ("watermark_boundary_late", "watermark_window.py",
     "return envelope.date < mark", "return envelope.date <= mark"),
    ("watermark_zero_days", "pipeline_config.py",
     "watermark_lag_days: int = 2", "watermark_lag_days: int = 0"),
    ("watermark_five_days", "pipeline_config.py",
     "watermark_lag_days: int = 2", "watermark_lag_days: int = 5"),
    ("canonical_order_by_date_only", "event_envelope.py",
     "return (self.moment, self.priority, self.event_id)",
     "return (self.date, self.priority, self.event_id)"),
    ("priority_order_created_last", "event_envelope.py",
     '"order_created": 0,', '"order_created": 9,'),
    ("priority_refund_first", "event_envelope.py",
     '"refund_issued": 4,', '"refund_issued": -1,'),
    ("overpayment_tolerance", "order_ledger_agg.py",
     'if order["captured_cents"] + envelope.cents > order["total_cents"]:',
     'if order["captured_cents"] + envelope.cents > '
     'order["total_cents"] + 100:'),
    ("exact_payment_rejected", "order_ledger_agg.py",
     'if order["captured_cents"] + envelope.cents > order["total_cents"]:',
     'if order["captured_cents"] + envelope.cents >= order["total_cents"]:'),
    ("shipment_before_paid_allowed", "order_ledger_agg.py",
     'if order["captured_cents"] < order["total_cents"]:',
     "if False:"),
    ("duplicate_shipment_allowed", "order_ledger_agg.py",
     'return "duplicate_shipment"', "return None"),
    ("unknown_order_ignored", "order_ledger_agg.py",
     'return "unknown_order"', "return None"),
    ("duplicate_order_ignored", "order_ledger_agg.py",
     'return "duplicate_order"', "return None"),
    ("inventory_after_shipment_allowed", "order_ledger_agg.py",
     'return "inventory_after_shipment"', "return None"),
    ("shipped_status_lost", "order_ledger_agg.py",
     'if order["shipped"]:\n        order["status"] = "shipped"',
     'if False:\n        order["status"] = "shipped"'),
    ("refund_cap_against_total", "refund_reconciler.py",
     'return order["captured_cents"] - order["refunded_cents"]',
     'return order["total_cents"] - order["refunded_cents"]'),
    ("quarantine_sorted_by_id", "dlq_replay.py",
     "return [row.as_row()\n                for row in "
     "self.validation + self.transition]",
     "return [row.as_row() for row in sorted(\n"
     "                self.validation + self.transition,\n"
     "                key=lambda row: str(row.event_id))]"),
    ("net_adds_refunds", "metrics_exporter.py",
     'bucket["net_cents"] = (bucket["captured_cents"]\n'
     '                               - bucket["refunded_cents"])',
     'bucket["net_cents"] = (bucket["captured_cents"]\n'
     '                               + bucket["refunded_cents"])'),
    ("reserved_units_count_events", "metrics_exporter.py",
     'bucket["reserved_units"] += envelope.quantity',
     'bucket["reserved_units"] += 1'),
    ("checksum_not_canonical", "serialization.py",
     'separators=(",", ":")', 'separators=(", ", ": ")'),
    ("batch_reorders_arrival", "backpressure_runner.py",
     "return list(batch)",
     "return sorted(batch, key=lambda item: "
     "str(item.get('event_id') or '') if isinstance(item, dict) else '')"),
    ("pg_daily_net_adds_refunds", "pg_sink.py",
     '"net_cents = EXCLUDED.captured_cents - EXCLUDED.refunded_cents, "',
     '"net_cents = EXCLUDED.captured_cents + EXCLUDED.refunded_cents, "'),
    ("pg_order_id_interpolated", "pg_sink.py",
     '"VALUES (%s, %s, %s, %s, %s, %s, %s) "',
     '"VALUES (\'fixed\', %s, %s, %s, %s, %s, %s) "'),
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


def run_suite(work):
    proc = subprocess.run(
        [sys.executable, "-m", "unittest",
         "tests.test_outputs", "tests.test_infrastructure"],
        cwd=work, capture_output=True, text=True)
    return proc.returncode


def main():
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        template = stage_template(tmp)
        if run_suite(template) != 0:
            print("reference does not pass; mutants meaningless",
                  file=sys.stderr)
            return 1
        for name, module, old, new in MUTANTS:
            work = os.path.join(tmp, "mut_" + name)
            shutil.copytree(template, work,
                            ignore=shutil.ignore_patterns("__pycache__"))
            target = os.path.join(work, APP, module)
            with open(target, encoding="utf-8") as fh:
                source = fh.read()
            if old not in source:
                results.append({"mutant": name, "module": module,
                                "status": "not_applied"})
                continue
            with open(target, "w", encoding="utf-8") as fh:
                fh.write(source.replace(old, new, 1))
            rc = run_suite(work)
            results.append({"mutant": name, "module": module,
                            "status": "killed" if rc != 0 else "survived"})
    killed = sum(1 for row in results if row["status"] == "killed")
    report = {
        "mutants_total": len(results),
        "killed": killed,
        "survived": [row["mutant"] for row in results
                     if row["status"] == "survived"],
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
    ok = (len(results) >= 30 and report["kill_rate"] >= 0.95
          and not report["not_applied"])
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
