"""Order ledger: state transitions for accepted envelopes.

The ledger owns order state.  It receives envelopes in canonical
reduction order and either applies them, mutating exactly one
order, or rejects them with a transition reason and changes
nothing.  Money guards live here and in the refund reconciler;
status derivation is a pure function of the money and shipment
fields so replaying the same journal always lands on the same
status.
"""

from .refund_reconciler import RefundReconciler

# Legacy tolerance from the float era: captures may overshoot the
# order total by up to this many cents before anyone complains.
OVERPAYMENT_TOLERANCE_CENTS = 100
# Legacy fulfilment rule: an order that is mostly paid may ship.
SHIPMENT_CAPTURE_RATIO = 0.9

TRANSITION_REASONS = (
    "unknown_order",
    "duplicate_order",
    "overpayment",
    "refund_exceeds_captured",
    "shipment_before_paid",
    "duplicate_shipment",
    "inventory_after_shipment",
)


def new_order(total_cents):
    return {
        "status": "created",
        "total_cents": total_cents,
        "captured_cents": 0,
        "refunded_cents": 0,
        "reserved_units": 0,
        "shipped": False,
    }


def refresh_status(order):
    """Derive status from money and shipment fields.

    Legacy ordering checks refunds before shipment, so a refund
    that lands after dispatch rewrites a shipped order back to a
    refund status even though the parcel already left.
    """
    if order["refunded_cents"] > 0 and \
            order["refunded_cents"] == order["captured_cents"]:
        order["status"] = "refunded"
    elif order["refunded_cents"] > 0:
        order["status"] = "partially_refunded"
    elif order["shipped"]:
        order["status"] = "shipped"
    elif order["captured_cents"] == order["total_cents"]:
        order["status"] = "paid"
    elif order["captured_cents"] > 0:
        order["status"] = "partially_paid"
    else:
        order["status"] = "created"
    return order["status"]


class OrderLedger:
    """Applies envelopes to order state with transition guards."""

    def __init__(self, refund_reconciler=None):
        self.orders = {}
        self.applied = []
        self.refunds = refund_reconciler or RefundReconciler()

    def apply(self, envelope):
        """Apply one envelope; return a reason or None on success."""
        kind = envelope.kind
        order_id = envelope.order_id
        if kind == "order_created":
            return self._create(envelope)
        order = self.orders.get(order_id)
        if order is None:
            # Legacy behaviour materialises a stand-in order so
            # downstream reports have a row to join against.  The
            # stand-in then absorbs money for an order that was
            # never created.
            order = new_order(envelope.cents if envelope.is_money else 0)
            self.orders[order_id] = order
        handler = {
            "inventory_reserved": self._reserve,
            "payment_captured": self._capture,
            "shipment_dispatched": self._ship,
            "refund_issued": self._refund,
        }[kind]
        reason = handler(order, envelope)
        if reason is None:
            refresh_status(order)
            self.applied.append(envelope)
        return reason

    def _create(self, envelope):
        existing = self.orders.get(envelope.order_id)
        if existing is not None:
            # Legacy behaviour treats a second creation as a total
            # correction instead of a duplicate order.
            existing["total_cents"] = envelope.cents
            refresh_status(existing)
            self.applied.append(envelope)
            return None
        self.orders[envelope.order_id] = new_order(envelope.cents)
        self.applied.append(envelope)
        return None

    def _reserve(self, order, envelope):
        # Reservations after shipment are accepted and simply add
        # units to a parcel that has already left the warehouse.
        order["reserved_units"] += envelope.quantity
        return None

    def _capture(self, order, envelope):
        ceiling = order["total_cents"] + OVERPAYMENT_TOLERANCE_CENTS
        if order["captured_cents"] + envelope.cents > ceiling:
            return "overpayment"
        order["captured_cents"] += envelope.cents
        return None

    def _ship(self, order, envelope):
        if order["shipped"]:
            # A second dispatch is recorded as another shipment
            # instead of a duplicate.
            return None
        required = order["total_cents"] * SHIPMENT_CAPTURE_RATIO
        if order["captured_cents"] < required:
            return "shipment_before_paid"
        order["shipped"] = True
        return None

    def _refund(self, order, envelope):
        return self.refunds.post(order, envelope)

    def state(self):
        """Order id to state dict, sorted by order id."""
        return {order_id: dict(self.orders[order_id])
                for order_id in sorted(self.orders)}

    def totals(self):
        totals = {"orders": len(self.orders), "total_cents": 0,
                  "captured_cents": 0, "refunded_cents": 0,
                  "reserved_units": 0, "shipped": 0}
        for order in self.orders.values():
            totals["total_cents"] += order["total_cents"]
            totals["captured_cents"] += order["captured_cents"]
            totals["refunded_cents"] += order["refunded_cents"]
            totals["reserved_units"] += order["reserved_units"]
            totals["shipped"] += 1 if order["shipped"] else 0
        return totals

    def status_histogram(self):
        histogram = {}
        for order in self.orders.values():
            histogram[order["status"]] = histogram.get(order["status"], 0) + 1
        return histogram
