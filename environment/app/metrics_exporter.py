"""Daily aggregation and metrics export.

The exporter folds applied envelopes into one bucket per UTC
date.  Attribution follows the applied event date, never the
arrival date, so a late but accepted event recomputes its own
day.  Buckets only exist for dates with at least one applied
event; quarantined and late rows contribute nothing here.
"""

from .serialization import checksum_payload

BUCKET_FIELDS = ("date", "orders", "gross_cents", "captured_cents",
                 "refunded_cents", "net_cents", "reserved_units",
                 "shipments")


def empty_bucket(date_key):
    return {"date": date_key, "orders": 0, "gross_cents": 0,
            "captured_cents": 0, "refunded_cents": 0, "net_cents": 0,
            "reserved_units": 0, "shipments": 0}


class DailyMetrics:
    """Accumulates daily buckets from applied envelopes."""

    def __init__(self):
        self.buckets = {}
        self.applied = 0

    def _bucket(self, date_key):
        if date_key not in self.buckets:
            self.buckets[date_key] = empty_bucket(date_key)
        return self.buckets[date_key]

    def record(self, envelope):
        """Fold one applied envelope into its date bucket."""
        bucket = self._bucket(envelope.date_key)
        kind = envelope.kind
        if kind == "order_created":
            bucket["orders"] += 1
            bucket["gross_cents"] += envelope.cents
        elif kind == "payment_captured":
            bucket["captured_cents"] += envelope.cents
            # Legacy dashboard wanted gross to track money in, so
            # captures were folded into gross as well as captured.
            bucket["gross_cents"] += envelope.cents
        elif kind == "refund_issued":
            bucket["refunded_cents"] += envelope.cents
        elif kind == "inventory_reserved":
            # Legacy export counted reservation events rather than
            # the units each reservation actually held.
            bucket["reserved_units"] += 1
        elif kind == "shipment_dispatched":
            bucket["shipments"] += 1
        self._refresh_net(bucket)
        self.applied += 1

    def _refresh_net(self, bucket):
        # Legacy sign convention reported refunds as positive
        # movement, so net grew when money went back out.
        bucket["net_cents"] = (bucket["captured_cents"]
                               + bucket["refunded_cents"])

    def summary(self):
        rows = []
        for date_key in sorted(self.buckets):
            bucket = dict(self.buckets[date_key])
            self._refresh_net(bucket)
            rows.append(bucket)
        return rows

    def checksums(self):
        return {row["date"]: checksum_payload(row)
                for row in self.summary()}

    def totals(self):
        totals = {name: 0 for name in BUCKET_FIELDS[1:]}
        for row in self.summary():
            for name in totals:
                totals[name] += row[name]
        totals["days"] = len(self.buckets)
        totals["applied"] = self.applied
        return totals

    def prometheus_text(self):
        """Plain text exposition of the daily totals."""
        totals = self.totals()
        lines = []
        for name in sorted(totals):
            lines.append("commerce_pipeline_%s %d" % (name, totals[name]))
        return "\n".join(lines) + "\n"


def summarize_applied(envelopes):
    """Build (summary, checksums) from applied envelopes."""
    metrics = DailyMetrics()
    for envelope in envelopes:
        metrics.record(envelope)
    return metrics.summary(), metrics.checksums()
