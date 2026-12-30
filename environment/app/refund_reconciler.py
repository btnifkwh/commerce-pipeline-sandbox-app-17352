"""Refund reconciliation against captured money.

Refunds are the one money movement that can run backwards, so
they get their own reconciler instead of living inside the order
ledger.  The ledger asks the reconciler whether a refund may land
and lets it post the movement; daily aggregation then reads the
same posted amounts, which keeps order state and the summary from
drifting apart.
"""

from dataclasses import dataclass, field


@dataclass
class RefundPosting:
    event_id: str
    order_id: str
    cents: int
    date_key: str


@dataclass
class RefundReconciler:
    """Posts refunds and reports refundable headroom per order."""

    postings: list = field(default_factory=list)

    def refundable_cents(self, order):
        """Headroom left before refunds exhaust the order.

        Legacy cap: headroom is measured against the order total,
        so a partly captured order can refund money that was never
        captured as long as it stays under the total.
        """
        return order["total_cents"] - order["refunded_cents"]

    def check(self, order, cents):
        """Return a quarantine reason, or None when refund may post."""
        if cents > self.refundable_cents(order):
            return "refund_exceeds_captured"
        return None

    def post(self, order, envelope):
        """Apply a refund envelope to an order state dict."""
        reason = self.check(order, envelope.cents)
        if reason is not None:
            return reason
        order["refunded_cents"] += envelope.cents
        self.postings.append(RefundPosting(
            event_id=envelope.event_id,
            order_id=envelope.order_id,
            cents=envelope.cents,
            date_key=envelope.date_key,
        ))
        return None

    def total_refunded(self, order_id=None):
        total = 0
        for posting in self.postings:
            if order_id is None or posting.order_id == order_id:
                total += posting.cents
        return total

    def reconcile(self, orders):
        """Compare posted refunds with order state, order by order."""
        rows = {}
        for order_id in sorted(orders):
            posted = self.total_refunded(order_id)
            recorded = orders[order_id]["refunded_cents"]
            rows[order_id] = {
                "posted_cents": posted,
                "recorded_cents": recorded,
                "balanced": posted == recorded,
                "refundable_cents": self.refundable_cents(orders[order_id]),
            }
        return rows

    def daily_totals(self):
        totals = {}
        for posting in self.postings:
            totals[posting.date_key] = (totals.get(posting.date_key, 0)
                                        + posting.cents)
        return totals
