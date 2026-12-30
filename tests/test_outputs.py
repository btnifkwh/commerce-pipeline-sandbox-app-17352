"""Behavior tests for the commerce pipeline contract in instruction.md."""
import hashlib
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "environment"))

from app.pipeline import parse_amount_cents, process_file, run_pipeline


def ev(eid, kind, oid="ord-1", day=5, hour=10, **extra):
    event = {
        "event_id": eid, "type": kind, "order_id": oid,
        "occurred_at": "2026-01-%02dT%02d:00:00Z" % (day, hour),
        "currency": "USD",
    }
    event.update(extra)
    return event


def reasons(result):
    return [(row["event_id"], row["reason"]) for row in result["quarantine"]]


class MoneyParsingTest(unittest.TestCase):
    def test_exact_cents(self):
        self.assertEqual(parse_amount_cents("129.99"), 12999)
        self.assertEqual(parse_amount_cents("7"), 700)
        self.assertEqual(parse_amount_cents("7.5"), 750)
        self.assertEqual(parse_amount_cents("0.01"), 1)
        self.assertEqual(parse_amount_cents("0.10"), 10)
        self.assertEqual(parse_amount_cents("-2.25"), -225)

    def test_rejects_float_contamination(self):
        for bad in (12.34, True, 7, None, "12.345", "abc", "", "1,000.00", "1e3"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                parse_amount_cents(bad)

    def test_ten_cent_items_sum_exactly(self):
        events = [ev("e1", "order_created", amount="0.30")]
        for index in range(3):
            events.append(ev("p%d" % index, "payment_captured", hour=11 + index,
                             amount="0.10"))
        result = run_pipeline(events)
        self.assertEqual(result["orders"]["ord-1"]["captured_cents"], 30)
        self.assertEqual(result["orders"]["ord-1"]["status"], "paid")


class ValidationTest(unittest.TestCase):
    def test_missing_field(self):
        result = run_pipeline([{"event_id": "x1", "type": "order_created"}])
        self.assertEqual(reasons(result), [("x1", "missing_field")])

    def test_non_dict_event(self):
        result = run_pipeline(["not an event"])
        self.assertEqual(reasons(result), [(None, "missing_field")])

    def test_unknown_type(self):
        result = run_pipeline([ev("x1", "order_cancelled", amount="1.00")])
        self.assertEqual(reasons(result), [("x1", "unknown_type")])

    def test_bad_timestamp(self):
        bad = ev("x1", "order_created", amount="1.00")
        bad["occurred_at"] = "last tuesday"
        self.assertEqual(reasons(run_pipeline([bad])), [("x1", "bad_timestamp")])

    def test_unsupported_currency(self):
        bad = ev("x1", "order_created", amount="1.00")
        bad["currency"] = "EUR"
        self.assertEqual(reasons(run_pipeline([bad])),
                         [("x1", "unsupported_currency")])

    def test_bad_and_non_positive_amounts(self):
        events = [
            ev("a", "order_created", oid="o1", amount="12.345"),
            ev("b", "order_created", oid="o2", amount="0.00"),
            ev("c", "order_created", oid="o3", amount="-5.00"),
            ev("d", "order_created", oid="o4", amount=9.99),
        ]
        self.assertEqual(reasons(run_pipeline(events)), [
            ("a", "bad_amount"), ("b", "non_positive_amount"),
            ("c", "non_positive_amount"), ("d", "bad_amount"),
        ])

    def test_missing_amount_is_missing_field(self):
        result = run_pipeline([ev("x1", "payment_captured")])
        self.assertEqual(reasons(result), [("x1", "missing_field")])

    def test_bad_quantity(self):
        events = [
            ev("o", "order_created", amount="10.00"),
            ev("q1", "inventory_reserved", quantity=0),
            ev("q2", "inventory_reserved", quantity=2.5),
            ev("q3", "inventory_reserved", quantity=True),
        ]
        self.assertEqual(reasons(run_pipeline(events)), [
            ("q1", "bad_quantity"), ("q2", "bad_quantity"), ("q3", "bad_quantity"),
        ])


class DedupeAndWatermarkTest(unittest.TestCase):
    def test_repeat_delivery_collapses(self):
        payment = ev("p1", "payment_captured", amount="40.00")
        events = [ev("o1", "order_created", amount="40.00"), payment, dict(payment)]
        result = run_pipeline(events)
        self.assertEqual(result["duplicates"], 1)
        self.assertEqual(result["orders"]["ord-1"]["captured_cents"], 4000)

    def test_first_delivery_wins_over_mutated_repeat(self):
        events = [
            ev("o1", "order_created", amount="40.00"),
            ev("p1", "payment_captured", amount="40.00"),
            ev("p1", "payment_captured", amount="99.00"),
        ]
        result = run_pipeline(events)
        self.assertEqual(result["duplicates"], 1)
        self.assertEqual(result["quarantine"], [])
        self.assertEqual(result["orders"]["ord-1"]["captured_cents"], 4000)

    def test_late_event_beyond_watermark_is_reported_not_applied(self):
        events = [
            ev("o1", "order_created", day=5, amount="100.00"),
            ev("p1", "payment_captured", day=5, amount="100.00"),
            ev("o2", "order_created", oid="ord-2", day=10, amount="10.00"),
            ev("r1", "refund_issued", day=6, amount="5.00"),
        ]
        result = run_pipeline(events)
        self.assertEqual(result["late_events"], ["r1"])
        self.assertEqual(result["orders"]["ord-1"]["refunded_cents"], 0)

    def test_event_exactly_on_watermark_is_accepted(self):
        events = [
            ev("o1", "order_created", day=5, amount="100.00"),
            ev("p1", "payment_captured", day=5, amount="100.00"),
            ev("o2", "order_created", oid="ord-2", day=10, amount="10.00"),
            ev("r1", "refund_issued", day=8, amount="5.00"),
        ]
        result = run_pipeline(events)
        self.assertEqual(result["late_events"], [])
        self.assertEqual(result["orders"]["ord-1"]["refunded_cents"], 500)
        day8 = [row for row in result["daily_summary"] if row["date"] == "2026-01-08"]
        self.assertEqual(day8[0]["refunded_cents"], 500)
        self.assertEqual(day8[0]["net_cents"], -500)


class ReductionTest(unittest.TestCase):
    def test_out_of_order_arrival_reduces_by_event_time(self):
        events = [
            ev("s1", "shipment_dispatched", day=6),
            ev("p1", "payment_captured", day=5, hour=12, amount="25.00"),
            ev("o1", "order_created", day=5, hour=9, amount="25.00"),
        ]
        result = run_pipeline(events)
        self.assertEqual(result["quarantine"], [])
        self.assertEqual(result["orders"]["ord-1"]["status"], "shipped")

    def test_same_timestamp_priority(self):
        events = [
            ev("r1", "refund_issued", amount="10.00"),
            ev("s1", "shipment_dispatched"),
            ev("p1", "payment_captured", amount="10.00"),
            ev("i1", "inventory_reserved", quantity=2),
            ev("o1", "order_created", amount="10.00"),
        ]
        result = run_pipeline(events)
        self.assertEqual(result["quarantine"], [])
        order = result["orders"]["ord-1"]
        self.assertEqual(order["status"], "shipped")
        self.assertEqual(order["refunded_cents"], 1000)
        self.assertEqual(order["reserved_units"], 2)

    def test_partial_payment_then_completion(self):
        events = [
            ev("o1", "order_created", amount="80.00"),
            ev("p1", "payment_captured", hour=11, amount="30.00"),
        ]
        self.assertEqual(run_pipeline(events)["orders"]["ord-1"]["status"],
                         "partially_paid")
        events.append(ev("p2", "payment_captured", hour=12, amount="50.00"))
        self.assertEqual(run_pipeline(events)["orders"]["ord-1"]["status"], "paid")

    def test_overpayment_quarantined_and_changes_nothing(self):
        events = [
            ev("o1", "order_created", amount="50.00"),
            ev("p1", "payment_captured", hour=11, amount="50.01"),
        ]
        result = run_pipeline(events)
        self.assertEqual(reasons(result), [("p1", "overpayment")])
        self.assertEqual(result["orders"]["ord-1"]["captured_cents"], 0)
        self.assertEqual(result["daily_summary"][0]["captured_cents"], 0)

    def test_exact_total_payment_is_not_overpayment(self):
        events = [
            ev("o1", "order_created", amount="50.00"),
            ev("p1", "payment_captured", hour=11, amount="20.00"),
            ev("p2", "payment_captured", hour=12, amount="30.00"),
        ]
        result = run_pipeline(events)
        self.assertEqual(result["quarantine"], [])
        self.assertEqual(result["orders"]["ord-1"]["status"], "paid")

    def test_refund_rules_and_statuses(self):
        base = [
            ev("o1", "order_created", amount="60.00"),
            ev("p1", "payment_captured", hour=11, amount="60.00"),
        ]
        too_much = run_pipeline(base + [ev("r1", "refund_issued", hour=12, amount="60.01")])
        self.assertEqual(reasons(too_much), [("r1", "refund_exceeds_captured")])
        partial = run_pipeline(base + [ev("r1", "refund_issued", hour=12, amount="15.00")])
        self.assertEqual(partial["orders"]["ord-1"]["status"], "partially_refunded")
        full = run_pipeline(base + [ev("r1", "refund_issued", hour=12, amount="60.00")])
        self.assertEqual(full["orders"]["ord-1"]["status"], "refunded")

    def test_shipment_rules(self):
        unpaid = run_pipeline([
            ev("o1", "order_created", amount="10.00"),
            ev("s1", "shipment_dispatched", hour=11),
        ])
        self.assertEqual(reasons(unpaid), [("s1", "shipment_before_paid")])
        twice = run_pipeline([
            ev("o1", "order_created", amount="10.00"),
            ev("p1", "payment_captured", hour=11, amount="10.00"),
            ev("s1", "shipment_dispatched", hour=12),
            ev("s2", "shipment_dispatched", hour=13),
            ev("i1", "inventory_reserved", hour=14, quantity=1),
        ])
        self.assertEqual(reasons(twice), [
            ("s2", "duplicate_shipment"), ("i1", "inventory_after_shipment"),
        ])

    def test_unknown_and_duplicate_order(self):
        result = run_pipeline([
            ev("p1", "payment_captured", oid="ghost", amount="1.00"),
            ev("o1", "order_created", amount="10.00"),
            ev("o2", "order_created", hour=11, amount="99.00"),
        ])
        self.assertEqual(reasons(result), [
            ("p1", "unknown_order"), ("o2", "duplicate_order"),
        ])
        self.assertEqual(result["orders"]["ord-1"]["total_cents"], 1000)

    def test_shipped_status_survives_later_refund(self):
        events = [
            ev("o1", "order_created", amount="20.00"),
            ev("p1", "payment_captured", hour=11, amount="20.00"),
            ev("s1", "shipment_dispatched", hour=12),
            ev("r1", "refund_issued", day=6, amount="20.00"),
        ]
        order = run_pipeline(events)["orders"]["ord-1"]
        self.assertEqual(order["status"], "shipped")
        self.assertEqual(order["refunded_cents"], 2000)


class SummaryTest(unittest.TestCase):
    def test_daily_summary_hand_computed(self):
        events = [
            ev("o1", "order_created", oid="ord-1", day=5, amount="100.00"),
            ev("i1", "inventory_reserved", oid="ord-1", day=5, quantity=3),
            ev("p1", "payment_captured", oid="ord-1", day=5, hour=11, amount="100.00"),
            ev("o2", "order_created", oid="ord-2", day=5, hour=12, amount="49.99"),
            ev("p2", "payment_captured", oid="ord-2", day=6, amount="49.99"),
            ev("s1", "shipment_dispatched", oid="ord-1", day=6, hour=11),
            ev("r1", "refund_issued", oid="ord-1", day=6, hour=12, amount="10.00"),
        ]
        result = run_pipeline(events)
        self.assertEqual(result["daily_summary"], [
            {"date": "2026-01-05", "orders": 2, "gross_cents": 14999,
             "captured_cents": 10000, "refunded_cents": 0, "net_cents": 10000,
             "reserved_units": 3, "shipments": 0},
            {"date": "2026-01-06", "orders": 0, "gross_cents": 0,
             "captured_cents": 4999, "refunded_cents": 1000, "net_cents": 3999,
             "reserved_units": 0, "shipments": 1},
        ])

    def test_partition_checksums_match_canonical_bucket(self):
        result = run_pipeline([ev("o1", "order_created", amount="3.50")])
        bucket = result["daily_summary"][0]
        expected = hashlib.sha256(json.dumps(
            bucket, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        self.assertEqual(result["partition_checksums"], {"2026-01-05": expected})

    def test_empty_stream(self):
        result = run_pipeline([])
        self.assertEqual(result["daily_summary"], [])
        self.assertEqual(result["orders"], {})
        self.assertEqual(result["duplicates"], 0)

    def test_quarantine_order_validation_then_transition(self):
        events = [
            ev("p1", "payment_captured", oid="ghost", amount="1.00"),
            ev("x1", "order_created", oid="ord-9", amount="bad"),
        ]
        self.assertEqual(reasons(run_pipeline(events)), [
            ("x1", "bad_amount"), ("p1", "unknown_order"),
        ])

    def test_process_file_writes_deterministic_outputs(self):
        events = [
            ev("o1", "order_created", amount="12.00"),
            ev("p1", "payment_captured", hour=11, amount="12.00"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            source = os.path.join(tmp, "events.jsonl")
            with open(source, "w", encoding="utf-8") as fh:
                for event in events:
                    fh.write(json.dumps(event) + "\n")
            first = os.path.join(tmp, "first")
            second = os.path.join(tmp, "second")
            process_file(source, first)
            process_file(source, second)
            for name in ("daily_summary.json", "order_states.json",
                         "quarantine.json", "late_report.json",
                         "partition_checksums.json"):
                with open(os.path.join(first, name), "rb") as fh:
                    left = fh.read()
                with open(os.path.join(second, name), "rb") as fh:
                    right = fh.read()
                self.assertEqual(left, right, name)
                self.assertTrue(left.endswith(b"\n"), name)
            with open(os.path.join(first, "daily_summary.json")) as fh:
                summary = json.load(fh)
            self.assertEqual(summary[0]["net_cents"], 1200)


class CoupledStageTest(unittest.TestCase):
    """Cases where two pipeline stages must agree with each other."""

    def test_lowercase_currency_is_not_the_supported_spelling(self):
        bad = ev("x1", "order_created", amount="1.00")
        bad["currency"] = "usd"
        self.assertEqual(reasons(run_pipeline([bad])),
                         [("x1", "unsupported_currency")])

    def test_mutated_repeat_with_bad_payload_still_counts_duplicate(self):
        events = [
            ev("o1", "order_created", amount="10.00"),
            ev("o1", "order_created", amount="not money"),
        ]
        result = run_pipeline(events)
        self.assertEqual(result["duplicates"], 1)
        self.assertEqual(result["quarantine"], [])
        self.assertEqual(result["orders"]["ord-1"]["total_cents"], 1000)

    def test_first_delivery_wins_even_when_first_is_invalid(self):
        events = [
            ev("o1", "order_created", amount="bad"),
            ev("o1", "order_created", amount="10.00"),
        ]
        result = run_pipeline(events)
        self.assertEqual(result["duplicates"], 1)
        self.assertEqual(reasons(result), [("o1", "bad_amount")])
        self.assertEqual(result["orders"], {})

    def test_same_day_clock_order_decides_shipment_guard(self):
        early_shipment = run_pipeline([
            ev("o1", "order_created", hour=8, amount="10.00"),
            ev("s1", "shipment_dispatched", hour=9),
            ev("p1", "payment_captured", hour=12, amount="10.00"),
        ])
        self.assertEqual(reasons(early_shipment),
                         [("s1", "shipment_before_paid")])
        self.assertEqual(early_shipment["orders"]["ord-1"]["status"], "paid")

    def test_refund_capped_by_captured_not_by_total(self):
        result = run_pipeline([
            ev("o1", "order_created", amount="100.00"),
            ev("p1", "payment_captured", hour=11, amount="40.00"),
            ev("r1", "refund_issued", hour=12, amount="40.01"),
        ])
        self.assertEqual(reasons(result),
                         [("r1", "refund_exceeds_captured")])
        self.assertEqual(result["orders"]["ord-1"]["refunded_cents"], 0)

    def test_mostly_paid_order_still_cannot_ship(self):
        result = run_pipeline([
            ev("o1", "order_created", amount="10.00"),
            ev("p1", "payment_captured", hour=11, amount="9.50"),
            ev("s1", "shipment_dispatched", hour=12),
        ])
        self.assertEqual(reasons(result), [("s1", "shipment_before_paid")])
        self.assertFalse(result["orders"]["ord-1"]["shipped"])

    def test_reserved_units_sum_quantities_not_events(self):
        result = run_pipeline([
            ev("o1", "order_created", amount="10.00"),
            ev("i1", "inventory_reserved", quantity=3),
            ev("i2", "inventory_reserved", quantity=4),
        ])
        self.assertEqual(result["daily_summary"][0]["reserved_units"], 7)
        self.assertEqual(result["orders"]["ord-1"]["reserved_units"], 7)

    def test_process_file_arrival_order_survives_batch_boundary(self):
        events = [ev("o0", "order_created", oid="ord-0", day=10,
                     amount="10.00")]
        for index in range(600):
            events.append(ev("f%04d" % index, "order_created",
                             oid="ord-f%04d" % index, day=10,
                             amount="1.00"))
        # A repeat of the first delivery and a late refund both sit
        # beyond the first intake batch.  Arrival order, not batch
        # sorting, must decide duplicate and late handling.
        events.append(ev("o0", "order_created", oid="ord-0", day=10,
                         amount="99.00"))
        events.append(ev("late1", "refund_issued", oid="ord-0", day=5,
                         amount="1.00"))
        with tempfile.TemporaryDirectory() as tmp:
            source = os.path.join(tmp, "events.jsonl")
            with open(source, "w", encoding="utf-8") as fh:
                for event in events:
                    fh.write(json.dumps(event) + "\n")
            result = process_file(source, os.path.join(tmp, "out"))
        self.assertEqual(result["duplicates"], 1)
        self.assertEqual(result["late_events"], ["late1"])
        self.assertEqual(result["orders"]["ord-0"]["total_cents"], 1000)
        self.assertEqual(result["orders"]["ord-0"]["refunded_cents"], 0)

    def test_process_file_batch_must_not_sort_by_event_id(self):
        # One full intake batch: day 5 orders first in arrival
        # order, then a day 10 order whose id sorts before all of
        # them.  Sorting the batch by id would move the day 10
        # event first and turn every day 5 event late.
        events = []
        for index in range(511):
            events.append(ev("z%04d" % index, "order_created",
                             oid="ord-z%04d" % index, day=5,
                             amount="1.00"))
        events.append(ev("a0000", "order_created", oid="ord-a",
                         day=10, amount="1.00"))
        with tempfile.TemporaryDirectory() as tmp:
            source = os.path.join(tmp, "events.jsonl")
            with open(source, "w", encoding="utf-8") as fh:
                for event in events:
                    fh.write(json.dumps(event) + "\n")
            result = process_file(source, os.path.join(tmp, "out"))
        self.assertEqual(result["late_events"], [])
        self.assertEqual(len(result["orders"]), 512)


if __name__ == "__main__":
    unittest.main()
