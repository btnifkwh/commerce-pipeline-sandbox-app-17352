"""Baseline commerce event pipeline (intentionally incomplete).

This starting point sums amounts with floats in arrival order. It does not
deduplicate deliveries, quarantine impossible transitions, apply a late
event watermark, or rebuild order state. The task is to replace it with a
deterministic reducer that satisfies instruction.md.
"""
import json
import os


def parse_amount_cents(value):
    return int(round(float(value) * 100))


def run_pipeline(events):
    days = {}
    for event in events:
        day = str(event.get("occurred_at", ""))[:10]
        bucket = days.setdefault(day, {
            "date": day, "orders": 0, "gross_cents": 0, "captured_cents": 0,
            "refunded_cents": 0, "net_cents": 0, "reserved_units": 0,
            "shipments": 0,
        })
        amount = 0
        try:
            amount = parse_amount_cents(event.get("amount", "0"))
        except Exception:
            amount = 0
        kind = event.get("type")
        if kind == "order_created":
            bucket["orders"] += 1
            bucket["gross_cents"] += amount
        elif kind == "payment_captured":
            bucket["captured_cents"] += amount
        elif kind == "refund_issued":
            bucket["refunded_cents"] += amount
        elif kind == "inventory_reserved":
            bucket["reserved_units"] += int(event.get("quantity", 1))
        elif kind == "shipment_dispatched":
            bucket["shipments"] += 1
        bucket["net_cents"] = bucket["captured_cents"] - bucket["refunded_cents"]
    summary = [days[d] for d in sorted(days) if d]
    return {
        "daily_summary": summary,
        "orders": {},
        "quarantine": [],
        "late_events": [],
        "duplicates": 0,
        "partition_checksums": {},
    }


def process_file(input_path, output_dir):
    events = []
    with open(input_path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                events.append(json.loads(line))
    result = run_pipeline(events)
    os.makedirs(output_dir, exist_ok=True)
    outputs = {
        "daily_summary.json": result["daily_summary"],
        "order_states.json": result["orders"],
        "quarantine.json": result["quarantine"],
        "late_report.json": result["late_events"],
        "partition_checksums.json": result["partition_checksums"],
    }
    for name, payload in outputs.items():
        with open(os.path.join(output_dir, name), "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, sort_keys=True)
            fh.write("\n")
    return result
